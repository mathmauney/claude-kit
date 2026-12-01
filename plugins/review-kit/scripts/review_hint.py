#!/usr/bin/env python3
"""UserPromptSubmit hook: when a prompt runs /code-review, point Claude at the review-kit:pr-review skill.

The skill holds the rules for reviewing a PR (latest target branch, new-file line numbers, verdict
buttons, follow-up watch). A hook makes them apply every time, including in sessions /review-queue
starts, instead of depending on the skill's description being matched.
"""
import json
import re
import sys

CODE_REVIEW = re.compile(r"^\s*/code-review(?:\s|$)")
HINT = ("This prompt runs /code-review. Before you review, load the `review-kit:pr-review` skill with the "
        "Skill tool and follow it alongside /code-review's own instructions.")


def hint_for(prompt):
    return HINT if CODE_REVIEW.match(prompt or "") else None


def main():
    try:
        payload = json.load(sys.stdin)
    except (ValueError, OSError):
        return
    hint = hint_for(payload.get("prompt"))
    if hint:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": hint}}))


if __name__ == "__main__":
    main()
