"""Parse the pinned specification tables and preserve their identifiers."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs/master-plan"
MASTER = DOCS / "SaneTrade_Master_Plan_FA_v2.2.md"
PLAN = DOCS / "SaneTrade_Codex_Execution_Plan_FA_v1.0.md"
DECISIONS = ROOT / "decisions/registry.yaml"
QUESTIONS = ROOT / "decisions/questions.yaml"


def rows(path, pattern):
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if re.match(pattern, line):
            yield [cell.strip() for cell in line.strip("|").split("|")]


def decisions():
    return [
        dict(id=i, topic=topic, value=None if status == "OPEN" else value,
             status=status.split(" (")[0].split(" + ")[0],
             source_status=status, source_value=value, rationale=rationale,
             revert=revert, owner_required=status in {"OPEN", "PROPOSED"},
             refs=["Master Plan v2.2 / Appendix A"])
        for i, topic, value, status, rationale, revert in rows(MASTER, r"^\| D-\d{3} \|")
    ]


def tasks():
    return {
        cells[0]: dict(title=cells[1], priority=cells[2], dependencies=[
            f"CX-{i}" for i in re.findall(r"\d{3}", cells[3])
        ], access=cells[4], gate=cells[5], checks=sorted(set(re.findall(
            r"\bA\d{2}\b", cells[7]
        ))))
        for cells in rows(PLAN, r"^\| CX-\d{3} \|.*\| P[0-3] \|")
    }


def trace():
    catalog = tasks()
    acceptance = {cells[0] for cells in rows(MASTER, r"^\| A\d{2} \|")}
    if acceptance != {f"A{i:02}" for i in range(1, 60)}:
        raise ValueError("Acceptance catalog mismatch")
    mapped = {check for task in catalog.values() for check in task["checks"]}
    missing = acceptance - mapped
    if missing or mapped - acceptance or len(catalog) != 123:
        raise ValueError(f"Trace coverage mismatch: {sorted(missing)}")
    pending = set(catalog)
    resolved = set()
    while pending:
        ready = {key for key in pending if set(catalog[key]["dependencies"]) <= resolved}
        if not ready:
            raise ValueError(f"Circular dependency or unknown task: {sorted(pending)}")
        pending -= ready
        resolved |= ready

    result = {}
    for key, title, section, tests in rows(MASTER, r"^\| REQ-\d{2} \|"):
        checks = re.findall(r"A\d{2}", tests)
        matches = {test: [key for key, task in catalog.items() if test in task["checks"]]
                   for test in checks}
        if key in result or not matches or any(not ids for ids in matches.values()):
            raise ValueError(f"Missing or duplicate requirement: {key}")
        result[key] = dict(title=title, section=section, checks=matches,
                           gates=sorted({catalog[key]["gate"]
                                         for ids in matches.values() for key in ids}))
    if len(result) != 37:
        raise ValueError("Requirement catalog mismatch")
    return result


def lint():
    import yaml

    source = decisions()
    actual = yaml.safe_load(DECISIONS.read_text(encoding="utf-8"))
    ids = {item["id"] for item in source}
    if ids != {f"D-{n:03}" for n in range(1, 44)} or len(source) != len(ids):
        raise ValueError("Missing or duplicate source decisions")
    if actual != source:
        raise ValueError("Decision registry differs from governing specification")
    body = MASTER.read_text(encoding="utf-8").split("## پیوست الف.", 1)[0]
    for start, end in re.findall(r"(D-\d{3})\s*\.\.\s*(?:D-)?(\d{3})", body):
        if end < start[2:] or f"D-{end}" not in ids:
            raise ValueError(f"Invalid decision range {start}..{end}")
    if set(re.findall(r"\bD-\d{3}\b", body)) - ids:
        raise ValueError("Unknown decision reference")
    trace()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["lint", "trace", "seed"])
    action = parser.parse_args().command
    if action == "seed":
        # JSON encoding is valid YAML 1.2 and avoids implicit scalar coercion.
        DECISIONS.write_text(json.dumps(decisions(), ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")
        questions = [
            dict(id=i.replace("*", ""), question=question, blocks=blocks,
                 does_not_block=nonblocking, status="OPEN")
            for i, question, blocks, nonblocking in rows(MASTER, r"^\| \*\*OQ-\d \|")
        ]
        if not questions:
            questions = [
                dict(id=i.replace("*", ""), question=question, blocks=blocks,
                     does_not_block=nonblocking, status="OPEN")
                for i, question, blocks, nonblocking
                in rows(MASTER, r"^\| \*\*OQ-\d\*\* \|")
            ]
        QUESTIONS.write_text(json.dumps(questions, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")
    elif action == "trace":
        print(json.dumps(trace(), ensure_ascii=True, indent=2))
    else:
        lint()
        print("43 decisions, 123 tasks, 37 requirements, 59 checks")
