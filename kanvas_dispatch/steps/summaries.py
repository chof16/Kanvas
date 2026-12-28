import json
import os
import shutil

from kanvas_board import text_files
from kanvas_dispatch import flow_settings
from kanvas_dispatch.flow_errors import FlowError


SOURCE_FILE = "source.json"


class SharedSummaries:
    def publish(self):
        self.published = True
        target = os.path.join(self.library, self.project)
        if not (self.config["share_summaries"] and self.config_path):
            shutil.rmtree(target, ignore_errors=True)
            return
        names = os.listdir(self.summaries)
        if not names:
            return
        os.makedirs(target, exist_ok=True)
        with open(os.path.join(target, SOURCE_FILE), "w", encoding="utf-8") as f:
            json.dump({"config": self.config_path}, f)
        for name in names:
            shutil.copyfile(os.path.join(self.summaries, name), os.path.join(target, name))

    def shared_by_others(self):
        folders = []
        for name in sorted(os.listdir(self.library)) if os.path.isdir(self.library) else []:
            folder = os.path.join(self.library, name)
            try:
                source = json.loads(text_files.read_text_file(os.path.join(folder, SOURCE_FILE)))["config"]
                if name != self.project and flow_settings.load_config(source)["share_summaries"]:
                    folders.append(folder)
            except (OSError, ValueError, KeyError, TypeError, FlowError):
                continue
        return folders

    def save_reading(self, run, reading):
        header = [f"# {run['task_id']} {run['role']}", "", f"- Project: {os.path.basename(self.repo)}",
                  f"- Repository: {self.repo}", f"- Commit: {run['head']}", "", reading, ""]
        with open(os.path.join(self.summaries, f"{run['task_id']}-{run['role']}.md"), "w", encoding="utf-8") as f:
            f.write("\n".join(header))
        self.publish()

    def reading_lines(self, reader, agent):
        lines = ["", "## Reading files", ""]
        if reader:
            lines.append(f"- When you need to read files, hand the reading to an Orca worker on the model {reader}. "
                         "Start it with Orca's `orchestration` skill (`orca orchestration worker-start --environment "
                         f"local --worktree current --agent {agent} --model {reader} --spec-file FILE`, with the file "
                         "outside the repository), never with your own tool's subagents. Ask it for a summary; it "
                         "changes nothing and starts no other agent. If it cannot be started, read them yourself.")
        else:
            lines.append("- Read the files you need yourself.")
        lines += ["- A summary helps you find things. It is not proof.",
                  f"- Earlier summaries of this project: {self.summaries}"]
        others = self.shared_by_others()
        if others:
            lines.append("- Summaries that other projects share, to find code worth reusing:")
            lines += [f"    - {folder}" for folder in others]
        lines.append("- Each summary names the repository and commit it describes. It is out of date for a file that "
                     "changed since. Check with `git -C FOLDER diff --name-only COMMIT -- FILE`, where FOLDER is your "
                     "own folder for this project and the named repository for another one. If git does not know the "
                     "commit, it is out of date.")
        return lines
