"""Owner choices are resolved before the first run/event is created. No API returns a value."""
from dataclasses import dataclass
import os
from pathlib import Path
import re

from .secret_store import protected
from .store import Conflict, uid

NAME = re.compile(r"[A-Z][A-Z0-9_]{0,63}")
SESSION = re.compile(r"[a-zA-Z0-9_-]{1,96}")
REF = re.compile(r"\{\{secret:(agent|project|temporary):([A-Z][A-Z0-9_]{0,63})\}\}")
# Labels let owners bring their own provider. A standalone digest or run id is not a credential.
LABEL = re.compile(
    r"""(?ix)(?<!\{\{)(?<![a-z0-9_])(?P<label>(?:[a-z][a-z0-9_]{0,48}_)?(?:api[ _-]?key|access[ _-]?token|"""
    r"""refresh[ _-]?token|client[ _-]?secret|password|passwd|secret|token)|访问令牌|密钥|密码)"""
    r"""["']?\s*(?:=|:|：|是|为)\s*(?:bearer\s+)?(?:'((?:\\.|[^'\\\n])+)'|"((?:\\.|[^"\\\n])+)"|`([^`\n]+)`|([^\s"'`，。；、]{4,}))""")
BEARER = re.compile(r"(?i)\bBearer[ \t]+([A-Za-z0-9._~+/=-]{8,})")
KNOWN = re.compile(
    r"(?<![A-Za-z0-9_-])(?:as_sk_[A-Za-z0-9_-]{12,}|sk[-_][A-Za-z0-9_-]{12,}|"
    r"gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,}|glpat-[\w-]{16,}|"
    r"xox[baprs]-[A-Za-z0-9-]{12,}|AIza[0-9A-Za-z_-]{30,}|AQ\.[0-9A-Za-z_.-]{24,}|(?:AKIA|ASIA)[A-Z0-9]{16}|"
    r"eyJ[a-zA-Z0-9_-]{10,}\.[a-zA-Z0-9_-]{8,}\.[a-zA-Z0-9_-]{8,})")
PEM = re.compile(r"-----BEGIN (?:[A-Z0-9]+ )?PRIVATE KEY-----[\s\S]+?-----END (?:[A-Z0-9]+ )?PRIVATE KEY-----")
PREFIXES = (("as_sk_", "ANYSEARCH_API_KEY"), ("sk-ant-", "ANTHROPIC_API_KEY"),
            ("sk-kimi-", "MIAO_KIMI_KEY"), ("sk-proj-", "OPENAI_API_KEY"),
            ("sk_live_", "STRIPE_SECRET_KEY"), ("gh", "GITHUB_TOKEN"),
            ("glpat-", "GITLAB_TOKEN"), ("AIza", "GOOGLE_API_KEY"), ("AQ.", "MIAO_GEMINI_KEY"), ("xox", "SLACK_TOKEN"))


@dataclass(repr=False)
class Hit:
    value: str
    name: str
    kind: str


def detect(text):
    """Deduplicate exact repeats and prefer a whole labelled value over an embedded fragment."""
    found = []
    for regex, default, kind in ((LABEL,"API_KEY","凭据"),(BEARER,"ACCESS_TOKEN","Bearer"),
                                 (KNOWN,"API_KEY","API Key"),(PEM,"PRIVATE_KEY","私钥")):
        for match in regex.finditer(text):
            n = (match.lastindex or 0)
            value = match[n]
            if regex is LABEL and n == 5:
                bare = value.rstrip(".,;:!?")
                if KNOWN.fullmatch(bare) or REF.fullmatch(bare):
                    value = bare
            if (not value.strip() or REF.fullmatch(value) or re.fullmatch(r"\$\{[A-Za-z_]\w*\}", value)
                    or value in ("[已隐藏]", "********")):
                continue
            name = default
            if regex is LABEL:
                label = re.sub("[ -]", "_", match["label"].upper())
                if label=="APIKEY":
                    label="API_KEY"
                name = label if NAME.fullmatch(label) else {"密码":"PASSWORD","访问令牌":"ACCESS_TOKEN"}.get(label,default)
            if name in ("API_KEY","ACCESS_TOKEN","TOKEN"):
                name = next((v for prefix,v in PREFIXES if value.startswith(prefix)),name)
            found.append((match.start(n),match.end(n),Hit(value,name,kind)))
    hits, names = {}, set()
    end = -1
    for a,b,item in sorted(found,key=lambda e:(e[0],-e[1])):
        if a < end:
            continue
        end = b
        if item.value in hits:
            continue
        base = item.name
        i = 1
        while item.name in names:
            i += 1
            item.name = f"{base[:58]}_{i}"
        names.add(item.name)
        hits[item.value] = item
    return list(hits.values())


def scrub(text):
    for h in sorted(detect(text), key=lambda h:-len(h.value)):
        text = text.replace(h.value, "[已隐藏]")
    return text


def reference(scope, name):
    return "{{secret:" + scope + ":" + name + "}}"


class Variables:
    def __init__(self, store, root, path):
        self.db = store.db
        self.project = os.path.normcase(str(root.resolve()))
        self.path = Path(path).resolve()
        if self.path.is_relative_to(root.resolve()):
            raise ValueError("keep variable storage outside the workspace")
        self.ready = False

    def _open(self):
        if not self.ready:
            self.path.parent.mkdir(exist_ok=True, parents=True)
            self.db.execute("ATTACH DATABASE ? AS vault", (str(self.path),))
            self.db.execute("ATTACH DATABASE ':memory:' AS transient")
            for db in ("vault","transient"):
                self.db.execute(f"CREATE TABLE IF NOT EXISTS {db}.variables (owner TEXT, name TEXT, "
                                "revision TEXT NOT NULL, value BLOB NOT NULL, PRIMARY KEY(owner,name))")
            self.ready = True

    def _key(self, scope, session):
        if scope == "temporary" and SESSION.fullmatch(session):
            return "transient.variables", session
        if scope == "project":
            return "vault.variables", self.project
        if scope == "agent":
            return "vault.variables", "*"
        raise ValueError("invalid scope")

    def items(self, session):
        self._open()
        rows = []
        for scope in ["project","agent"] + (["temporary"] if session else []):
            table, owner = self._key(scope,session)
            for (key,) in self.db.execute(f"SELECT name FROM {table} WHERE owner=? ORDER BY name",(owner,)):
                rows.append(dict(scope=scope,name=key,ref=reference(scope,key)))
        return rows

    def inspect(self, text, session):
        if not isinstance(text,str):
            raise ValueError()
        hits = detect(text)
        existing = self.items(session) if hits else []
        return [dict(index=i, name=h.name, kind=h.kind, hint=f"第 {i+1} 项 · 出现 {text.count(h.value)} 次",
                     existing=[v["scope"] for v in existing if v["name"]==h.name]) for i,h in enumerate(hits)]

    def forget(self, scope, name, session):
        self._open()
        table,owner = self._key(scope,session)
        with self.db:
            return self.db.execute(f"DELETE FROM {table} WHERE owner=? AND name=?", (owner,name)).rowcount

    def lookup(self, session, ref, *, reveal=False, revision=None):
        match = REF.fullmatch(ref)
        if not match:
            raise ValueError()
        self._open()
        scope, name = match.groups()
        table,owner = self._key(scope,session)
        row = self.db.execute(f"SELECT revision,value FROM {table} WHERE owner=? AND name=?", (owner,name)).fetchone()
        if not row or revision is not None and revision != row["revision"]:
            return None
        if not reveal:
            return row["revision"]
        return (row["value"] if scope=="temporary" else protected(row["value"],save=False)).decode()

    def prepare(self, session, text, choices=None, confirmed=False):
        hits = detect(text)
        if not hits and not choices:
            return text, None
        if not isinstance(choices,list) or len(choices)!=len(hits):
            raise Conflict("secret_choice_required")
        indexes = {x["index"]:x for x in choices if isinstance(x,dict) and type(x.get("index")) is int}
        if set(indexes)!=set(range(len(hits))):
            raise ValueError("invalid secret selection")
        replacements = {}
        writes = {}
        for i,h in enumerate(hits):
            choice = indexes[i]
            scope = choice["scope"]
            if scope=="direct":
                if confirmed is not True:
                    raise Conflict("direct_confirmation_required")
                continue
            self._key(scope, session)
            name = choice["name"]
            if not NAME.fullmatch(name) or any(v.value.lower() in name.lower() for v in hits if len(v.value)>3):
                raise ValueError("invalid variable name")
            ref = reference(scope,name)
            if ref in writes:
                raise Conflict("duplicate_variable")
            writes[ref] = (scope,name,h.value,choice.get("replace") is True)
            replacements[h.value] = ref
        if not writes:
            return text, None
        self._open()
        # Single substitution pass: never rewrite a newly generated reference.
        pattern = re.compile("|".join(re.escape(k) for k in sorted(replacements,key=len,reverse=True)))
        clean = pattern.sub(lambda m:replacements[m[0]],text)

        def save(fresh):
            for ref,(scope,name,value,replace) in writes.items():
                found = self.lookup(session,ref,reveal=True)
                if found == value:
                    continue
                if not fresh:
                    raise Conflict("message_id reused with different credential")
                if found is not None and not replace:
                    raise Conflict("secret_exists")
                table,owner = self._key(scope,session)
                raw = value.encode()
                if scope != "temporary":
                    if os.name!="nt":
                        raise Conflict("persistent variable protection unavailable")
                    raw = protected(raw,save=True)
                self.db.execute(f"INSERT OR REPLACE INTO {table} VALUES(?,?,?,?)",(owner,name,uid(),raw))
        return clean, save
