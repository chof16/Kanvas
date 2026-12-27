import os
import re

from kanvas_board import text_files
from kanvas_dispatch import flow_settings
from kanvas_board.errors import KanvasError
from kanvas_dispatch.flow_errors import FlowError


FRONTMATTER = re.compile(r"\A---\n.*?^---[ \t]*$", re.S | re.M)


def skill_name(role):
    return f"kanvas-{'reviewer' if role == 'retest' else role}"


def skill_path(folder, role):
    return os.path.join(os.path.expanduser(folder), skill_name(role), "SKILL.md")


def skill_body(path):
    try:
        text = text_files.read_text_file(path).lstrip("\ufeff").replace("\r\n", "\n")
    except (OSError, ValueError, KanvasError):
        return ""
    if text.startswith("---\n"):
        header = FRONTMATTER.match(text)
        text = text[header.end():] if header else ""
    return text.strip()


class SkillChecks:
    def skill(self, role):
        return skill_body(skill_path(self.config["skills_folder"], role))

    def require_skills(self):
        missing = [f"{skill_name(role)} (looked for {skill_path(self.config['skills_folder'], role)})"
                   for role in flow_settings.AGENT_ROLES if not self.skill(role)]
        if missing:
            raise FlowError("Missing or empty role skill, so nothing was started:\n  " + "\n  ".join(missing))

    def has_skill(self, task_id, role):
        if self.skill(role):
            return True
        name = skill_name(role)
        where = f"{self.config['skills_folder'].rstrip('/')}/{name}/SKILL.md"
        self.report(task_id, f"The skill {name} is missing or empty, so no {role} is started. Looked for {where}.")
        return False
