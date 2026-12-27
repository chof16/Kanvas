import hashlib
import os
import re
import stat
import threading

from kanvas_board.errors import KanvasError


# ---------------------------------------------------------------------------
# Images
# ---------------------------------------------------------------------------


# Images live next to the board in FILES_DIR, each named by a hash of its bytes, and Markdown refers to them by that
# relative path. The same image pasted twice is one file, and a file never changes once written.
FILES_DIR = "kanvas-files"
MAX_IMAGE = 10 * 1024 * 1024
IMAGE_TYPES = {"png": "image/png", "jpg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}
FILE_REF_RE = re.compile(re.escape(FILES_DIR) + r"/([0-9a-f]{16})\.(png|jpg|gif|webp)\b")


def image_type(data):
    """The extension of a PNG, JPEG, GIF or WebP image, from its first bytes; None for anything else.
    SVG is left out on purpose: it can carry scripts."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def files_dir(board_path):
    # Next to the real board, as writes are, so every link to a board shares its images.
    return os.path.join(os.path.dirname(os.path.realpath(board_path)), FILES_DIR)


def image_name(data):
    """The name an image is kept under, such as 0123abcd.png; refuses what is not an image Kanvas accepts."""
    ext = image_type(data)
    if ext is None:
        raise KanvasError("Only PNG, JPEG, GIF and WebP images can be attached")
    if len(data) > MAX_IMAGE:
        raise KanvasError(f"The image is larger than {MAX_IMAGE // (1024 * 1024)} MB")
    return f"{hashlib.sha256(data).hexdigest()[:16]}.{ext}"


def store_image(board_path, data):
    """Keeps an image next to the board and returns the path Markdown uses for it, as in kanvas-files/0123abcd.png."""
    name = image_name(data)
    folder = files_dir(board_path)
    target = os.path.join(folder, name)
    # A link or other file under the image's name is replaced by the image itself.
    if read_image(board_path, f"{FILES_DIR}/{name}") is None:
        os.makedirs(folder, exist_ok=True)
        tmp = f"{target}.{os.getpid()}-{threading.get_ident()}.tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, target)
    return f"{FILES_DIR}/{name}"


def image_path(board_path, ref):
    """The file on disk for a path such as kanvas-files/0123abcd.png, or None when the path is not one."""
    m = FILE_REF_RE.fullmatch(ref)
    return os.path.join(files_dir(board_path), f"{m.group(1)}.{m.group(2)}") if m else None


def read_image(board_path, ref):
    """The bytes of a board's image, or None. Only a regular file whose bytes match its name counts: a link or other
    file put in kanvas-files/ under an image's name, as a cloned project could, is never read out."""
    target = image_path(board_path, ref)
    if target is None:
        return None
    try:
        if not stat.S_ISREG(os.lstat(target).st_mode):
            return None
        with open(target, "rb") as f:
            data = f.read(MAX_IMAGE + 1)
        return data if image_name(data) == os.path.basename(target) else None
    except (OSError, KanvasError):
        return None


def image_refs(board):
    """The images that descriptions and notes refer to, in order of first use."""
    refs = {}
    for t in board["tasks"]:
        for text in [t.get("desc") or ""] + [n.get("text") or "" for n in t.get("notes", [])]:
            for m in FILE_REF_RE.finditer(str(text)):
                refs.setdefault(m.group(0), t["id"])
    return refs


def image_problems(board_path, board):
    """Warnings about images referred to but missing, and images in the folder that nothing refers to."""
    refs, warnings = image_refs(board), []
    for ref, tid in refs.items():
        if read_image(board_path, ref) is None:
            warnings.append(f"{tid}: image {ref} is missing, or is not the image its name says")
    try:
        names = sorted(os.listdir(files_dir(board_path)))
    except OSError:
        names = []
    for name in names:
        ref = f"{FILES_DIR}/{name}"
        if FILE_REF_RE.fullmatch(ref) and ref not in refs:
            warnings.append(f"{ref} is not used by any task; delete it if you no longer need it")
    return warnings
