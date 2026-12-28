import base64
import json
import os
from html import escape

from kanvas_board import installation, text_files
from kanvas_board.commands import command_helpers
from kanvas_board.board import board_files, board_model, image_files
from kanvas_board.errors import KanvasError


SNAPSHOT_TAG = '<script id="kanvas-snapshot" type="application/json"></script>'


def cmd_export(args):
    path = command_helpers.board_path(args)
    board = board_files.load_board(path)
    html = text_files.read_text_file(installation.HTML_FILE)
    if SNAPSHOT_TAG not in html:
        raise KanvasError("kanvas.html has no snapshot slot")
    data = json.dumps(board_files.canonical(board), ensure_ascii=False).replace("<", "\\u003c")
    data = board_files.LONE_SURROGATE.sub(lambda m: "\\u%04x" % ord(m.group()), data)
    tag = SNAPSHOT_TAG.replace('json">', f'json" data-at="{board_model.now_iso()}" data-name="{escape(board_files.board_name(path))}">{data}', 1)
    # The images go inside the snapshot, so it stays one file to share.
    images = {}
    for ref in image_files.image_refs(board):
        data = image_files.read_image(path, ref)
        if data is not None:
            images[ref] = f"data:{image_files.IMAGE_TYPES[ref.rsplit('.', 1)[1]]};base64,{base64.b64encode(data).decode('ascii')}"
    if images:
        tag += f'<script id="kanvas-files" type="application/json">{json.dumps(images)}</script>'
    out = os.path.abspath(args.output)
    text_files.write_text_atomic(out, html.replace(SNAPSHOT_TAG, tag, 1))
    extra = f" and {len(images)} image{'' if len(images) == 1 else 's'}" if images else ""
    print(f"Wrote {command_helpers.rel(out)}: a read-only snapshot of {len(board['tasks'])} tasks{extra}. Open or share it as is.")
