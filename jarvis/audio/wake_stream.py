"""The "Jarvis" detector's score for each 80 ms of sound: what openWakeWord's Model.predict gives with a detector that
judges every frame (wakeword.verifier_threshold 0), for about a fifth of the work.

Sound becomes a melspectrogram, that becomes speech embeddings, and the detector looks at the latest few. openWakeWord's
network for the embeddings looks at 76 melspectrogram frames (0.76 s), and is run on all of them again for every 8 new
ones: nine tenths of what scoring cost. None of its layers pads in time, so all but the newest steps of every layer are
numbers it worked out 80 ms earlier. The same network, read from the same file, is given those back: each
layer that spans three steps gets the last two of its previous input as an extra input ("past"), and hands on the
latest two. The weights and the arithmetic are the original's; the results differ by float rounding only.

The melspectrogram is an ordinary one (a 512-sample window, moved on by 160) that openWakeWord's network works out by
convolution; here it is an FFT, with the window and mel bands read from that network's file. openWakeWord also ran its
own "hey jarvis" model on every frame, and with a threshold of 0 its answer is never used: it isn't run.

The files are read, and the network edited, in their own format (protobuf) because the onnx package isn't installed and
is needed for nothing else.
"""

import collections
from pathlib import Path

import numpy as np
import onnxruntime as ort

HOP, FFT = 160, 512  # samples between melspectrogram frames, and in each
OVERLAP = 480  # samples of the frame before that a frame's melspectrogram starts with
BANDS = 32
STEP = 8     # melspectrogram frames per embedding
WINDOW = 76  # melspectrogram frames one embedding looks at
NO_SCORE = 5  # frames after reset() that openWakeWord scores 0

# Field numbers from onnx.proto.
_MODEL_GRAPH, _NODE, _INITIALIZER, _INPUT, _OUTPUT, _VALUE_INFO = 7, 1, 5, 11, 12, 13
_FLOAT, _INT64 = 1, 7


def _varint(b: bytes, i: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        value |= (b[i] & 127) << shift
        shift += 7
        i += 1
        if b[i - 1] < 128:
            return value, i


def _fields(b: bytes):
    """(field number, value, the field's own bytes) of a protobuf message; value is bytes or a number."""
    i = 0
    while i < len(b):
        start = i
        key, i = _varint(b, i)
        kind = key & 7
        if kind == 0:
            value, i = _varint(b, i)
        else:
            size = {1: 8, 5: 4}.get(kind)
            if size is None:
                size, i = _varint(b, i)
            value, i = b[i:i + size], i + size
        yield key >> 3, value, b[start:i]


def _number(n: int) -> bytes:
    n &= (1 << 64) - 1
    out = b""
    while n > 127:
        out += bytes([n & 127 | 128])
        n >>= 7
    return out + bytes([n])


def _put(field: int, value) -> bytes:
    if isinstance(value, int):
        return _number(field << 3) + _number(value)
    value = value.encode() if isinstance(value, str) else value
    return _number(field << 3 | 2) + _number(len(value)) + value


def _node(op: str, inputs: list[str], outputs: list[str], axis: int | None = None) -> bytes:
    body = b"".join(_put(1, i) for i in inputs) + b"".join(_put(2, o) for o in outputs) + _put(4, op)
    if axis is not None:
        body += _put(5, _put(1, "axis") + _put(3, axis) + _put(20, 2))
    return _put(_NODE, body)


def _int64(name: str, value: int) -> bytes:
    return _put(_INITIALIZER, _put(1, 1) + _put(2, _INT64) + _put(8, name) + _put(9, np.int64(value).tobytes()))


def _tensor(field: int, name: str, shape: list[int | str]) -> bytes:
    dims = b"".join(_put(1, _put(1 if isinstance(d, int) else 2, d)) for d in shape)
    return _put(field, _put(1, name) + _put(2, _put(1, _put(1, _FLOAT) + _put(2, dims))))


def _tensors(path: Path) -> dict[str, np.ndarray]:
    """The network's 32-bit float weights by name."""
    graph = next(v for f, v, _ in _fields(path.read_bytes()) if f == _MODEL_GRAPH)
    found = {}
    for field, value, _ in _fields(graph):
        if field == _INITIALIZER:
            dims = [v for f, v, _ in _fields(value) if f == 1]
            rest = {f: v for f, v, _ in _fields(value)}
            if rest[2] == _FLOAT and 9 in rest and all(isinstance(d, int) for d in dims):
                found[rest[8].decode()] = np.frombuffer(rest[9], np.float32).reshape(dims)
    return found


def streaming_model(path: Path) -> tuple[bytes, list[tuple[int, int]]]:
    """The network with a "past" input and output for every layer that spans three steps, and the
    (channels, bands) of each."""
    model = path.read_bytes()
    graph = next(v for f, v, _ in _fields(model) if f == _MODEL_GRAPH)
    nodes, kept, weights = [], [], {}
    for field, value, raw in _fields(graph):
        if field == _NODE:
            node = {f: [v for g, v, _ in _fields(value) if g == f] for f in (1, 2, 4, 5)}
            nodes.append(([n.decode() for n in node[1]], [n.decode() for n in node[2]], node[4][0].decode(),
                          b"".join(_put(5, a) for a in node[5])))
        elif field not in (_INPUT, _OUTPUT, _VALUE_INFO):
            name = None
            if field == _INITIALIZER:
                dims = []
                for f, v, _ in _fields(value):
                    if f == 1:
                        dims += [v] if isinstance(v, int) else list(v)  # every size in it is under 128
                    elif f == 8:
                        name = v.decode()
                weights[name] = dims
            kept.append((name, raw))
    if [n[2] for n in (nodes[0], nodes[-1])] != ["Reshape", "Reshape"]:
        raise ValueError(f"{path.name} isn't the speech-embedding network this was written for")
    first, last = nodes[0][1][0], nodes[-1][0][0]
    out, pasts, bands = [], [], BANDS
    ends = [_tensor(_INPUT, first, [1, 1, "frames", bands])], [_tensor(_OUTPUT, last, [1, 96, "steps", 1])]
    for inputs, outputs, op, attributes in nodes[1:-1]:
        if op == "Conv" and weights[inputs[1]][2] == 3:
            i, channels = len(pasts), weights[inputs[1]][1]
            pasts.append((channels, bands))
            ends[0].append(_tensor(_INPUT, f"past{i}", [1, channels, f"kept{i}", bands]))
            ends[1].append(_tensor(_OUTPUT, f"next{i}", [1, channels, f"keep{i}", bands]))
            out += [_node("Concat", [f"past{i}", inputs[0]], [f"joined{i}"], axis=2),
                    _node("Slice", [f"joined{i}", "minus2", "end", "time"], [f"next{i}"])]
            inputs = [f"joined{i}", *inputs[1:]]
        elif op == "MaxPool":
            bands //= 2
        body = b"".join(_put(1, n) for n in inputs) + b"".join(_put(2, n) for n in outputs) + _put(4, op) + attributes
        out.append(_put(_NODE, body))
    kept = [raw for name, raw in kept if name not in (nodes[0][0][1], nodes[-1][0][1])]  # the reshapes' own
    numbers = [_int64("minus2", -2), _int64("end", 2 ** 62), _int64("time", 2)]
    graph = b"".join(out + kept + numbers + ends[0] + ends[1])
    return b"".join(_put(f, graph) if f == _MODEL_GRAPH else raw for f, _, raw in _fields(model)), pasts


class StreamingEmbedding:
    def __init__(self, path: Path):
        options = ort.SessionOptions()
        options.intra_op_num_threads = options.inter_op_num_threads = 1
        model, pasts = streaming_model(path)
        self._session = ort.InferenceSession(model, sess_options=options, providers=["CPUExecutionProvider"])
        names = [i.name for i in self._session.get_inputs()]
        self._mel, self._names = names[0], names[1:]
        self._empty = [np.zeros((1, channels, 0, bands), np.float32) for channels, bands in pasts]
        self.reset()

    def reset(self):
        self._past = self._empty

    def __call__(self, mel: np.ndarray) -> np.ndarray:
        """The embeddings (one per row) that end within these new melspectrogram frames, a multiple of STEP of them;
        after reset(), WINDOW or more."""
        out, *self._past = self._session.run(None, {self._mel: mel[None, None], **dict(zip(self._names, self._past))})
        return out[0, :, :, 0].T


class Melspectrogram:
    def __init__(self, path: Path):
        weights = _tensors(path)
        self._window = weights["0.stft.conv_real.weight"][0, 0]  # the cosine at 0 Hz is 1: what's left is the window
        self._bands = weights["1.melW"]

    def __call__(self, sound: np.ndarray) -> np.ndarray:
        frames = np.lib.stride_tricks.sliding_window_view(sound, FFT)[::HOP]
        spectrum = np.fft.rfft(frames * self._window)
        power = (spectrum.real ** 2 + spectrum.imag ** 2) @ self._bands
        decibels = 10 * np.log10(np.maximum(power, 1e-10))
        return np.maximum(decibels, decibels.max() - 80) / 10 + 2  # the scale openWakeWord gives its embeddings


class WakeScorer:
    """In place of openWakeWord's Model, for WakeWordListener: predict() a frame at a time."""

    def __init__(self, melspectrogram: Path, embedding: Path, detector, key: str):
        self._melspectrogram, self._embedding = Melspectrogram(melspectrogram), StreamingEmbedding(embedding)
        self._detector, self._key = detector, key
        self._embeddings = collections.deque(maxlen=len(detector.mean) // 96)
        # Frames before the one being scored that the detector's embeddings reach back over.
        self._reach = -(-(WINDOW + STEP * (self._embeddings.maxlen - 1)) // STEP) - 1
        self.reset()

    def reset(self):
        self._embedding.reset()
        self._embeddings.clear()
        self._before = None  # the last OVERLAP samples heard; None right after a reset
        self._heard = 0

    def hear(self, frames: list[np.ndarray]):
        """Take in frames whose own scores aren't wanted: only as many as the next frame's score can depend on."""
        self._heard += len(frames)
        if len(frames) > self._reach and self._before is not None:
            self._before = frames[-self._reach - 1][-OVERLAP:]
            frames = frames[-self._reach:]
        mel = []
        for frame in frames:
            if self._before is None:
                sound = frame.astype(np.float32)
            else:
                sound = np.concatenate((self._before, frame)).astype(np.float32)
            mel.append(self._melspectrogram(sound))
            if self._before is None:  # openWakeWord starts from a melspectrogram of ones
                mel.insert(0, np.ones((WINDOW - len(mel[0]), BANDS), np.float32))
            self._before = frame[-OVERLAP:]
        self._embeddings.extend(self._embedding(np.concatenate(mel)))

    def predict(self, frame: np.ndarray) -> dict[str, float]:
        self.hear([frame])
        if self._heard <= NO_SCORE:
            return {self._key: 0.0}
        return {self._key: float(self._detector.predict_proba([self._embeddings])[0, 1])}
