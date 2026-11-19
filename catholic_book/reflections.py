"""Scripture and saint reflections written by an LLM (local Ollama or Claude API).

Outputs are cached on disk, so re-running a month never regenerates text you
already have (delete cache/llm/ to regenerate).
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import re

import requests

LEGACY_SYSTEM = (
    "You write short devotional reflections for a faithful Roman Catholic family's "
    "daily prayer book. Stay faithful to Catholic teaching and the Catechism. "
    "Write warm, concrete, plain prose with no headings, no bullet points, and no "
    "markdown. Do not invent quotations, dates, or historical facts; if you are not "
    "sure of a detail, leave it out."
)
SYSTEM = LEGACY_SYSTEM + (
    " Your entire reply is printed, unedited, in the book, and there is no one to "
    "answer questions. Output only the reflection itself: never add notes, caveats, "
    "questions, offers to revise, or comments about the request or the text you were "
    "given, and never address the person who asked. If the supplied text looks "
    "incomplete or mismatched, quietly write from the citation and the day's "
    "liturgical context instead of mentioning it."
)

# Paragraphs that talk to the requester instead of the reader.
META = re.compile(
    r"\b(you (pasted|provided|sent|shared|gave me|included)|the text (you|provided|above)|"
    r"if you('d| would)? (like|want|send|share|provide)|let me know|i can (rewrite|revise|adjust|"
    r"expand|shorten)|i('ve| have) (based|written|kept)|here is (a|the|your)|here's (a|the|your)|"
    r"as requested|word count|\bnote:|quick note|i hope this|feel free to|would you like)\b",
    re.I)


class Reflector:
    def __init__(self, backend: str, model: str | None, cache_dir: Path,
                 ollama_url: str = "http://localhost:11434"):
        self.backend = backend
        self.cache_dir = Path(cache_dir) / "llm"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.ollama_url = ollama_url.rstrip("/")
        if backend == "anthropic":
            self.model = model or "claude-sonnet-5-5"
            self.api_key = os.environ.get("ANTHROPIC_API_KEY")
            if not self.api_key:
                raise SystemExit("Set ANTHROPIC_API_KEY to use --llm anthropic")
        elif backend == "ollama":
            self.model = model or "llama3.1:8b"
        elif backend == "claude-code":
            # Uses your Claude Pro/Max login through the Claude Code CLI.
            self.model = model or "opus"
            self.claude_bin = shutil.which("claude")
            if not self.claude_bin:
                raise SystemExit("Claude Code CLI not found. Install it, run `claude` once "
                                 "and log in with your Claude account, then try again.")
        else:
            self.model = None

    @property
    def enabled(self) -> bool:
        return self.backend in ("ollama", "anthropic", "claude-code")

    # ------------------------------------------------------------------ core
    def _complete(self, prompt: str, max_tokens: int = 700) -> str | None:
        key = hashlib.sha1(f"{self.backend}|{self.model}|{SYSTEM}|{prompt}".encode()).hexdigest()
        path = self.cache_dir / f"{key}.json"
        legacy = self.cache_dir / (hashlib.sha1(
            f"{self.backend}|{self.model}|{LEGACY_SYSTEM}|{prompt}".encode()).hexdigest() + ".json")
        for cached in (path, legacy):
            if cached.exists():
                text = json.loads(cached.read_text())["text"]
                if not META.search(text) and clean_output(text):
                    return clean_output(text)  # good: reuse, no new call
                break  # had a note to the requester: regenerate below
        try:
            if self.backend == "claude-code":
                text = self._claude_code(prompt)
                if text is None:
                    return None
            elif self.backend == "ollama":
                r = requests.post(f"{self.ollama_url}/api/chat", timeout=600, json={
                    "model": self.model, "stream": False,
                    "messages": [{"role": "system", "content": SYSTEM},
                                 {"role": "user", "content": prompt}],
                    "options": {"temperature": 0.6},
                })
                r.raise_for_status()
                text = r.json()["message"]["content"]
            else:
                r = requests.post("https://api.anthropic.com/v1/messages", timeout=300, headers={
                    "x-api-key": self.api_key, "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                }, json={
                    "model": self.model, "max_tokens": max_tokens, "system": SYSTEM,
                    "messages": [{"role": "user", "content": prompt}],
                })
                r.raise_for_status()
                text = "".join(c.get("text", "") for c in r.json()["content"])
        except requests.ConnectionError:
            hint = ("is Ollama running? start it with `ollama serve`"
                    if self.backend == "ollama" else "check your network")
            print(f"  ! can't reach {self.backend} ({hint}); skipping reflections for this run")
            self.backend = "none"
            return None
        except Exception as exc:  # noqa: BLE001 - never let one day kill the month
            print(f"  ! reflection failed ({self.backend}): {exc}")
            return None
        raw = _strip_thinking(text).strip()
        text = clean_output(raw)
        if text != raw:
            print("  (removed a note the model added to the reflection)")
        if not text:
            return None
        path.write_text(json.dumps({"prompt": prompt, "text": text}))
        return text

    def _claude_code(self, prompt: str) -> str | None:
        env = dict(os.environ)
        # If ANTHROPIC_API_KEY is set, Claude Code bills the API instead of
        # your subscription — drop it so the subscription login is used.
        env.pop("ANTHROPIC_API_KEY", None)
        with tempfile.TemporaryDirectory() as tmp:  # empty dir: no project context loaded
            proc = subprocess.run(
                [self.claude_bin, "-p", "--model", self.model,
                 "--system-prompt", SYSTEM, "--output-format", "json",
                 "--permission-mode", "dontAsk", "--disallowedTools",
                 "Bash,Edit,Write,Read,WebFetch,WebSearch,Agent"],
                input=prompt, capture_output=True, text=True, cwd=tmp, env=env, timeout=600,
            )
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError:
            print(f"  ! claude-code returned no JSON: {(proc.stderr or proc.stdout)[:300]}")
            return None
        if data.get("is_error") or proc.returncode != 0:
            msg = str(data.get("result") or proc.stderr)[:300]
            print(f"  ! claude-code error: {msg}")
            if any(k in msg.lower() for k in ("limit", "login", "auth", "not logged")):
                print("  ! disabling reflections for this run")
                self.backend = "none"
            return None
        return data.get("result", "")

    # --------------------------------------------------------------- prompts
    def scripture(self, day_label: str, gospel_citation: str, gospel_text: str,
                  first_reading: str = "") -> str | None:
        if not self.enabled or not gospel_text:
            return None
        prompt = (
            f"Day: {day_label}\nGospel: {gospel_citation}\n\n{gospel_text[:6000]}\n\n"
            + (f"First reading (for context):\n{first_reading[:2500]}\n\n" if first_reading else "")
            + "Write a reflection of about 250 words on this Gospel for a married father "
              "and his family. Draw out one central truth, connect it to daily life, and "
              "end with one short sentence of prayer addressed to the Lord."
        )
        return self._complete(prompt)

    def saint(self, day_label: str, celebration: str, source_notes: str,
              optional: list[str] | None = None) -> str | None:
        if not self.enabled:
            return None
        if source_notes:
            prompt = (
                f"Day: {day_label}\nCelebration: {celebration}\n\n"
                f"Notes about today's saint or feast:\n{source_notes[:4000]}\n\n"
                "Write about 220 words: first a brief account of the saint's life (or the "
                "meaning of the feast), relying on the notes and well-established facts only, "
                "then a short reflection on what a family today can learn from it."
            )
        elif optional:
            prompt = (
                f"Day: {day_label}\nCelebration: {celebration}\n"
                f"Optional memorials today: {'; '.join(optional)}\n\n"
                "Choose the one optional memorial a family would find most inspiring. Begin "
                "your answer with that saint's name on its own line, then about 200 words: a "
                "brief account of their life using well-established facts only, and what a "
                "family today can learn from them."
            )
        else:
            prompt = (
                f"Day: {day_label}\nCelebration: {celebration}\n\n"
                "Today has no obligatory memorial in the U.S. calendar. Choose one well-known "
                "saint whose memorial falls on this calendar date in the Roman Martyrology or "
                "the General Roman Calendar (an optional memorial is ideal). Begin your answer "
                "with the saint's name on its own line, then about 200 words: a brief account of "
                "their life using well-established facts only, and what a family today can "
                "learn from them. If you are not confident about which saint is commemorated "
                "on this date, write instead about a virtue suited to the liturgical season."
            )
        return self._complete(prompt)


def clean_output(text: str) -> str:
    """Drop any paragraph addressed to the requester (notes, offers, questions)
    and markdown leftovers, keeping only the reflection."""
    text = _strip_thinking(text or "").strip()
    text = re.sub(r"^\s*#+\s.*$", "", text, flags=re.M)          # markdown headings
    text = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: m.group(1) or m.group(2), text)
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    keep = []
    for p in paras:
        if META.search(p) or re.match(r"^(---|\*\*\*|___)$", p):
            continue
        keep.append(p)
    # A leading title line ("Reflection", "Saint Clement I: A Life of Faith")
    if len(keep) > 1 and len(keep[0]) < 60 and not re.search(r"[.!?]$", keep[0]) \
            and re.search(r"reflection|meditation|^title\b", keep[0], re.I):
        keep.pop(0)
    # A trailing question to the user ("Would you like…?") is never part of a reflection
    while keep and keep[-1].endswith("?") and re.search(r"\byou\b", keep[-1], re.I) and len(keep) > 1:
        keep.pop()
    return "\n\n".join(keep).strip()


def _strip_thinking(text: str) -> str:
    # Some local reasoning models (e.g. deepseek-r1, qwen3) emit <think> blocks.
    import re
    return re.sub(r"<think>.*?</think>", "", text, flags=re.S)


def to_html(text: str | None) -> str:
    if not text:
        return ""
    import html
    paras = [p.strip() for p in text.replace("\r", "").split("\n\n") if p.strip()]
    return "\n".join(f"<p>{html.escape(p).replace(chr(10), '<br>')}</p>" for p in paras)
