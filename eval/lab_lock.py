"""실험 실행기와 화면이 같은 파일을 잠가 동시 장애 주입을 방지한다."""
from contextlib import contextmanager
import os


@contextmanager
def lab_lock(path):
    with path.open("a+b") as lock:
        if os.name == "nt":
            import errno
            import msvcrt

            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                if exc.errno == errno.EACCES:
                    raise BlockingIOError("이미 실행 중인 실험이 있습니다.") from exc
                raise
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
