"""Kokoro's decoder, worked out one stage at a time.

mlx builds the whole sentence's computation and runs it at the end, so the decoder's wide upsampling layers
(three branches per stage, at audio rate) all hold their working buffers at once: 1-2 GB for one sentence.
Running each stage as soon as it is built frees the last stage's buffers first. The arithmetic is the same,
in the same order, so the audio is identical (tmp/kokoro_mem_check.py).
"""

import mlx.core as mx
from mlx_audio.tts.models.kokoro import istftnet

_original = {}


def _generator_call(self, x, s, f0):
    leaky_relu = istftnet.leaky_relu
    f0 = self.f0_upsamp(f0[:, None].transpose(0, 2, 1))
    har_source, noi_source, uv = self.m_source(f0)
    har_source = mx.squeeze(har_source.transpose(0, 2, 1), axis=1)
    har_spec, har_phase = self.stft.transform(har_source)
    har = mx.concatenate([har_spec, har_phase], axis=1)
    har = har.swapaxes(2, 1)
    mx.eval(har, x)
    del f0, har_source, noi_source, uv, har_spec, har_phase
    for i in range(self.num_upsamples):
        x = leaky_relu(x, negative_slope=0.1)
        x_source = self.noise_convs[i](har)
        x_source = x_source.swapaxes(2, 1)
        x_source = self.noise_res[i](x_source, s)
        x = x.swapaxes(2, 1)
        x = self.ups[i](x, mx.conv_transpose1d)
        x = x.swapaxes(2, 1)
        if i == self.num_upsamples - 1:
            x = self.reflection_pad(x)
        x = x + x_source
        del x_source
        mx.eval(x)
        xs = None
        for j in range(self.num_kernels):
            if xs is None:
                xs = self.resblocks[i * self.num_kernels + j](x, s)
            else:
                xs += self.resblocks[i * self.num_kernels + j](x, s)
            mx.eval(xs)
        x = xs / self.num_kernels
        del xs
    x = leaky_relu(x, negative_slope=0.01)
    x = x.swapaxes(2, 1)
    x = self.conv_post(x, mx.conv1d)
    x = x.swapaxes(2, 1)
    spec = mx.exp(x[:, : self.post_n_fft // 2 + 1, :])
    phase = mx.sin(x[:, self.post_n_fft // 2 + 1:, :])
    return self.stft.inverse(spec, phase)


def _decoder_call(self, asr, F0_curve, N, s):
    s = mx.array(s)
    F0 = self.F0_conv(F0_curve[:, None, :].swapaxes(2, 1), mx.conv1d).swapaxes(2, 1)
    N = self.N_conv(N[:, None, :].swapaxes(2, 1), mx.conv1d).swapaxes(2, 1)
    x = mx.concatenate([asr, F0, N], axis=1)
    x = self.encode(x, s)
    asr_res = self.asr_res[0](asr.swapaxes(2, 1), mx.conv1d).swapaxes(2, 1)
    mx.eval(x, asr_res, F0, N)
    res = True
    for block in self.decode:
        if res:
            x = mx.concatenate([x, asr_res, F0, N], axis=1)
        x = block(x, s)
        mx.eval(x)
        if hasattr(block, "upsample_type") and block.upsample_type != "none":
            res = False
    return self.generator(x, s, F0_curve)


def install():
    if not _original:
        _original["gen"], _original["dec"] = istftnet.Generator.__call__, istftnet.Decoder.__call__
    istftnet.Generator.__call__ = _generator_call
    istftnet.Decoder.__call__ = _decoder_call


def uninstall():
    if _original:
        istftnet.Generator.__call__, istftnet.Decoder.__call__ = _original["gen"], _original["dec"]
