import os
import threading
import time


def read_text_file(path):
    with open(path, "rb") as f:
        return f.read().decode("utf-8-sig")


def write_text_atomic(path, text):
    path = os.path.realpath(path)  # Replace a link's target, not the link.
    tmp = f"{path}.{os.getpid()}-{threading.get_ident()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        for _ in range(40):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                # Windows refuses to replace a file another process is reading.
                time.sleep(0.05)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
