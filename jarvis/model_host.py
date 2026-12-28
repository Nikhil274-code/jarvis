"""Gemma, Whisper and Kokoro each run in a child process that is started at the wake word and ends at
the idle unload. Unloading the models in-process freed their GPU memory, but the libraries they pulled in
(transformers, mlx-vlm, spaCy and misaki's pronunciation data, numba, scipy) can't be unloaded: Jarvis
stayed at ~900 MB between conversations instead of ~260 MB. Ending the processes gives all of it back.

The main process keeps the mic, wake word, recorder, UI, tools and agent; RemoteBrain, Transcriber and
KokoroSpeaker send their model work here. One process per model, not one for all three: loading them side
by side in one process (one GIL) made Gemma ready ~1.5 s later. Each child does its work on one thread, as
in-process: MLX ties a model's arrays to the thread that uses it.

Child:  python -m jarvis.model_host <socket fd> <brain|stt|tts>
"""

import logging
import os
import pickle
import queue
import socket
import subprocess
import sys
import threading
import traceback
import warnings
from concurrent.futures import Future, ThreadPoolExecutor, wait
from multiprocessing.connection import Connection

from jarvis.config import ROOT

STOP_TIMEOUT = 5  # seconds the child gets to exit before it is killed
FINISH_TIMEOUT = 300  # seconds stop() waits for requests already running


class ModelHostError(RuntimeError):
    pass


class ModelHost:
    """The main-process end of one model's process. call() starts the child if it isn't running;
    stop() ends it."""

    def __init__(self, lane: str, spare: bool = False):
        self.lane = lane  # "brain", "stt" or "tts"
        # Keep a child running between conversations that has imported its libraries but loaded no
        # model (~90 MB): a fresh one spends ~0.8 s importing mlx-vlm and transformers, which a short
        # request ("what time is it?") would otherwise wait for.
        self.spare = spare
        self._config: dict | None = None
        self._proc: subprocess.Popen | None = None
        self._conn: Connection | None = None
        self._lock = threading.Lock()       # starting/stopping, and the request table
        self._send_lock = threading.Lock()
        self._sock: socket.socket | None = None
        self._pending: dict[int, tuple[Future, object]] = {}  # id -> (result, on_text or None)
        self._loaded = False
        self._next_id = 0

    def configure(self, config: dict):
        """The child gets the main process's config, so both run with the same settings."""
        self._config = config
        if self.spare:
            with self._lock:
                if not self.running:
                    self._start()

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _start(self):
        if self._config is None:
            raise ModelHostError("model_host.configure(config) was never called")
        mine, theirs = socket.socketpair()
        # Jarvis.app is an embedded interpreter whose sys.executable is the project's venv python; cwd
        # puts the project on the child's path, as `python -m jarvis` does.
        self._proc = subprocess.Popen([sys.executable, "-m", "jarvis.model_host", str(theirs.fileno()), self.lane],
                                      pass_fds=[theirs.fileno()], cwd=ROOT)
        theirs.close()
        self._sock = mine
        self._conn = Connection(os.dup(mine.fileno()))
        self._pending = {}  # this child's requests; a stopped child's reader can only fail its own
        self._loaded = False  # the child has been asked for something, so it may hold a model
        self._conn.send(self._config)
        threading.Thread(target=self._read, args=(self._conn, self._proc, self._pending),
                         name="model-host-read", daemon=True).start()

    def stop(self):
        """Ends the child and with it all its memory (a spare one takes its place). Its unfinished
        requests fail."""
        with self._lock:
            busy = [future for future, _ in self._pending.values()]
        # As in-process, where unloading waited for the model's thread: lecture notes or an announcement
        # still being written finish first.
        wait(busy, timeout=FINISH_TIMEOUT)
        with self._lock:
            if not self._loaded and self.running:
                return  # only the spare is running: nothing to give back
            proc, sock, self._proc, self._conn, self._sock = self._proc, self._sock, None, None, None
            if self.spare:
                self._start()
        if proc is None:
            return
        # shutdown, not just close: it also wakes the reader blocked in recv(). The child exits on EOF.
        sock.shutdown(socket.SHUT_RDWR)
        sock.close()
        try:
            proc.wait(STOP_TIMEOUT)
        except subprocess.TimeoutExpired:
            print(f"[models] the {self.lane} process didn't exit in {STOP_TIMEOUT} s; killing it")
            proc.kill()
            proc.wait()

    def call(self, method: str, *args, on_text=None) -> Future:
        """Runs the child's method, starting the child if needed. on_text(text) is called (on the reader thread) with each streamed text update, and its
        return value is sent back to the child: True stops generation, as in-process."""
        future: Future = Future()
        with self._lock:
            if not self.running:
                if self._proc is not None:
                    print(f"[models] the {self.lane} process had exited (code {self._proc.poll()}); starting it again")
                self._start()
            self._loaded = True
            self._next_id += 1
            rid = self._next_id
            self._pending[rid] = (future, on_text)
            conn = self._conn
        self._send(conn, ("call", rid, method, args, on_text is not None))
        return future

    def _send(self, conn: Connection, message):
        try:
            with self._send_lock:
                conn.send(message)
        except (OSError, ValueError) as e:  # the child is gone; its reader fails what's pending
            print(f"[models] couldn't reach the {self.lane} process: {e}")

    def _read(self, conn: Connection, proc: subprocess.Popen, pending: dict):
        while True:
            try:
                kind, rid, value = conn.recv()
            except (EOFError, OSError):
                break
            except Exception as e:  # a reply that doesn't unpickle: without it a request would wait forever
                print(f"[models] unreadable reply from the {self.lane} process ({e!r}); ending it")
                proc.kill()
                break
            if kind == "text":
                future, on_text = pending.get(rid, (None, None))
                try:
                    stop = bool(on_text(value)) if on_text else True
                except BaseException as e:  # the request fails with it, as in-process; the child stops writing
                    stop = True
                    with self._lock:
                        pending.pop(rid, None)
                    if future is not None and not future.done():
                        future.set_exception(e)
                self._send(conn, ("ack", rid, stop))
                continue
            with self._lock:
                future, _ = pending.pop(rid, (None, None))
            if future is None:
                continue
            if kind == "done":
                future.set_result(value)
            else:
                future.set_exception(value)
        conn.close()
        with self._lock:
            stopped = self._proc is not proc
            left = list(pending.values())
            pending.clear()
        why = f"the {self.lane} process was stopped" if stopped else \
            f"the {self.lane} process exited unexpectedly (code {proc.wait()})"
        if not stopped:
            print(f"[models] {why}")
        for future, _ in left:
            if not future.done():
                future.set_exception(ModelHostError(why))


HOSTS = {"brain": ModelHost("brain", spare=True), "stt": ModelHost("stt"), "tts": ModelHost("tts")}


def configure(config: dict):
    for host in HOSTS.values():
        host.configure(config)


def call(lane: str, method: str, *args, on_text=None) -> Future:
    return HOSTS[lane].call(method, *args, on_text=on_text)


def preload(lane: str, method: str, *args):
    """A call nobody waits on; a failure is still printed, and the next real call fails loudly."""
    def report(future):
        if future.exception() is not None:
            print(f"[models] {lane} {method} failed: {future.exception()!r}")
    call(lane, method, *args).add_done_callback(report)


def stop(lane: str):
    HOSTS[lane].stop()


# Spare GPU memory MLX may keep between steps of one call, per process. Enough for generating without allocating
# afresh at every step; the rest goes back to macOS.
SPARE_MB = {"brain": 256, "stt": 64, "tts": 64}


def quiet_libraries():
    """Hide warnings the libraries print on every wake-up; they are known and harmless, and
    buried the lines that matter in the log."""
    warnings.filterwarnings("ignore", message=r"`torch\.jit\.script` is not supported")
    warnings.filterwarnings("ignore", message=r"At least one mel filter has all zero values")
    logging.getLogger("phonemizer").setLevel(logging.ERROR)


# --- the child -----------------------------------------------------------------------------------

class _Models:
    """What runs in a child: its one model, loaded on first use, always on the same thread."""

    def __init__(self, config: dict):
        self.config = config
        self.brain = None
        self.kokoro = None

    # brain lane
    def _brain(self):
        if self.brain is None:
            from jarvis.brain import make_local_brain
            self.brain = make_local_brain(self.config)
        return self.brain

    def brain_preload(self, prefix_for):
        brain = self._brain()
        if prefix_for is not None and hasattr(brain, "warm_prefix"):
            brain.warm_prefix(*prefix_for)
        brain.preload()
        # A new process compiles MLX's GPU kernels on first use (~0.5 s per model, which the old
        # long-lived process paid once); a one-token reply does that now, while the user talks.
        brain.write_text([{"role": "user", "content": "Hi"}], max_tokens=1)

    def brain_chat(self, messages, tools, images, temperature, force_tool=False, on_text=None):
        brain = self._brain()
        if temperature is not None:
            brain.temperature = temperature
        if force_tool:
            return brain.chat(messages, tools, images, on_text=on_text, force_tool=True)
        return brain.chat(messages, tools, images, on_text=on_text)

    def brain_write_text(self, messages, max_tokens):
        return self._brain().write_text(messages, max_tokens=max_tokens)

    # stt lane
    def stt_preload(self, model):
        # No warm-up transcription here (unlike brain_preload): it competed with Gemma's load for the GPU
        # and made short requests slower, while the early transcription absorbs the first-use cost.
        import mlx.core as mx
        from mlx_whisper.transcribe import ModelHolder

        from jarvis.audio import whisper_lowmem
        whisper_lowmem.install()
        ModelHolder.get_model(model, mx.float16)

    def stt_transcribe(self, kwargs):
        import mlx_whisper

        from jarvis.audio import whisper_lowmem
        whisper_lowmem.install()  # fused attention: peak 1.46 -> 0.95 GB, ~90 ms faster (2026-12-11)
        result = mlx_whisper.transcribe(**kwargs)
        segments = result.get("segments") or []
        # How sure Whisper was: background talk and TV come out as low-probability text, not silence.
        return {"text": result["text"],
                "logprob": min((s["avg_logprob"] for s in segments), default=0.0),
                "no_speech": max((s["no_speech_prob"] for s in segments), default=0.0)}

    # every lane: how much memory the model library holds, for the 8 GB budget (tmp/peak_mem.sh)
    def memory(self, reset: bool = False) -> dict:
        import mlx.core as mx
        out = {"in_use_mb": mx.get_active_memory() / 2**20, "spare_mb": mx.get_cache_memory() / 2**20,
               "peak_mb": mx.get_peak_memory() / 2**20}
        if reset:
            mx.reset_peak_memory()
        return out

    brain_memory = stt_memory = tts_memory = memory

    # tts lane
    def tts_preload(self):
        if self.kokoro is None:
            from jarvis.voice.kokoro import load_kokoro
            self.kokoro = load_kokoro(self.config["voice"])

    def tts_synthesize(self, text):
        from jarvis.voice.kokoro import synthesize
        self.tts_preload()
        return synthesize(self.kokoro, self.config["voice"], text)


def serve(fd: int, lane: str):
    conn = Connection(fd)
    config = conn.recv()
    # Imported here, on the main thread, before the worker starts: the worker importing numpy (for Whisper)
    # while this thread unpickled a request's audio (which imports numpy too) deadlocked the import lock.
    import numpy  # noqa: F401
    # MLX keeps freed GPU memory for reuse; uncapped, the hearing process sat on 678 MB it wasn't using, which
    # counted against the 8 GB budget (2026-12-10). Each call also hands its spare memory back when it ends.
    import mlx.core as mx
    mx.set_cache_limit(SPARE_MB[lane] * 2**20)
    quiet_libraries()
    models = _Models(config)
    worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix=lane)
    if lane == "brain":
        worker.submit(models._brain)  # the imports, not the model: see ModelHost.spare
    send_lock = threading.Lock()
    acks: dict[int, queue.Queue] = {}

    def send(message):
        with send_lock:
            conn.send(message)

    def run(rid, method, args, streams):
        kwargs = {}
        if streams:
            acks[rid] = answers = queue.Queue()
            last = [None, False]

            def on_text(text):
                # Asked only when the speakable text changed; the same text gets the same answer.
                if text != last[0]:
                    send(("text", rid, text))
                    last[:] = [text, answers.get()]
                return last[1]
            kwargs["on_text"] = on_text
        try:
            result = getattr(models, f"{lane}_{method}")(*args, **kwargs)
            if method != "memory":
                import mlx.core as mx
                mx.clear_cache()
            send(("done", rid, result))
        except Exception as e:
            # Only the error's type and place: its message could quote what was said.
            print("".join(traceback.format_tb(e.__traceback__)) + type(e).__name__, file=sys.stderr)
            try:  # the main process must get an error it can read, or the request waits forever
                error = pickle.loads(pickle.dumps(e))
            except Exception:
                error = ModelHostError(f"{type(e).__name__}: {e}")
            send(("error", rid, error))
        finally:
            acks.pop(rid, None)

    while True:
        try:
            message = conn.recv()
        except (EOFError, OSError):
            break
        if message[0] == "ack":
            if answers := acks.get(message[1]):
                answers.put(message[2])
        else:
            _, rid, method, args, streams = message
            worker.submit(run, rid, method, args, streams)
    # The main process stopped us (or died): skip the slow teardown of the models and libraries.
    os._exit(0)


if __name__ == "__main__":
    serve(int(sys.argv[1]), sys.argv[2])
