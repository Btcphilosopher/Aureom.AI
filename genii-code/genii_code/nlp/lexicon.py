"""Vocabulary of the rule-based language engine."""

from __future__ import annotations

import re

# --------------------------------------------------------------------------- programming languages

#: Unambiguous names, matched case-insensitively.
STRONG_LANGUAGES: dict[str, str] = {
    r"python": "python", r"golang": "go", r"kotlin": "kotlin", r"type\s?script": "typescript", r"java\s?script": "javascript",
    r"node(?:\.?js)?": "javascript", r"c\+\+": "cpp", r"cpp": "cpp", r"c#": "csharp", r"c\s?sharp": "csharp", r"java": "java",
    r"system\s?verilog": "systemverilog", r"verilog": "systemverilog", r"vhdl": "vhdl", r"haskell": "haskell", r"php": "php",
    r"cuda": "cuda", r"opencl": "opencl", r"bash": "bash", r"shell script": "bash", r"powershell": "powershell", r"lua": "lua",
    r"fastapi": "python", r"django": "python", r"flask": "python", r"jetpack compose": "kotlin",
}  # fmt: skip

#: Names that are also ordinary words or letters. They count only when written as the language's name
#: (capitalised) or when the words around them say a language is meant.
WEAK_LANGUAGES: dict[str, str] = {
    "Rust": "rust", "Go": "go", "R": "r", "C": "c", "Swift": "swift", "Dart": "dart", "Ruby": "ruby", "Scala": "scala",
    "Julia": "julia", "Zig": "zig", "SQL": "sql",
}  # fmt: skip
_BEFORE = r"(?:in|using|use|with|to|into|from|as|and|or|a|an|the|this|that|some|,)"
_AFTER = (r"(?:module|crate|package|library|backend|service|server|application|app|program|project|code|component|engine|"
          r"kernel|extension|implementation|binding|bindings|version|port|script|scripts|api|statistical|statistics|analysis|"
          r"dashboard|frontend|worker|cli|tool|routine|function|compiler|toolchain|for)")  # fmt: skip
_NOT_LANGUAGE = {
    "r": r"R(?:\s?&\s?D|[-²]|\s?squared|\s?values?\b|\.)", "c": r"C(?:\+\+|#|\s?sharp|-suite|\.\s?[A-Z])",
    "go": r"Go(?:es|\s+(?:to|through|back|over|ahead|live|on)\b)",
}  # fmt: skip


def find_languages(text: str) -> list[tuple[int, int, str]]:
    """Language mentions as (start, end, id), in order of appearance."""
    found: list[tuple[int, int, str]] = []

    def free(start: int, end: int) -> bool:
        return all(end <= s or start >= e for s, e, _ in found)

    for pattern, language in sorted(STRONG_LANGUAGES.items(), key=lambda kv: -len(kv[0])):
        for m in re.finditer(rf"(?<![\w.]){pattern}(?![\w+#])", text, re.I):
            if free(m.start(), m.end()):
                found.append((m.start(), m.end(), language))
    for name, language in WEAK_LANGUAGES.items():
        for m in re.finditer(rf"(?<![\w.&/-]){name}(?![\w+#&])", text, re.I):
            if not free(m.start(), m.end()):
                continue
            blocked = _NOT_LANGUAGE.get(language)
            if blocked and re.match(blocked, text[m.start() :]):
                continue
            before = re.search(rf"\b{_BEFORE}\s*$|,\s*$", text[: m.start()], re.I)
            after = re.match(rf"\s+{_AFTER}\b", text[m.end() :], re.I)
            written_as_name = m.group(0) == name
            single_letter = len(name) == 1
            if single_letter:
                accept = written_as_name and bool(before or after)
            elif written_as_name:
                sentence_start = not text[: m.start()].strip() or text[: m.start()].rstrip()[-1:] in ".!?:"
                accept = bool(before or after) or not sentence_start
            else:
                accept = bool(re.search(r"\b(?:in|using|use|into|to)\s*$", text[: m.start()], re.I)) and not re.match(r"\s+(?:to|on|and\s+corrosion|damage|proof)", text[m.end() :])
            if accept:
                found.append((m.start(), m.end(), language))
    return sorted(found)


# --------------------------------------------------------------------------- roles, types, stores

ROLES: list[tuple[str, str]] = [
    ("statistics", r"statistic\w*|econometric\w*|quantitative analysis"),
    ("mobile", r"mobile|android|ios|phone"),
    ("dashboard", r"dashboard|desktop|gui|user interface|\bui\b|front.?end|client app|visuali[sz]ation"),
    ("processing", r"processing|high.performance|performance.critical|kernel|number.crunching|numeric\w* core|hot path"),
    ("compute", r"comput\w+|calculation|analysis|analytic\w*|engine|algorithm\w*|numerical|scientific"),
    ("backend", r"back.?end|server|service|\bapis?\b|business logic"),
    ("database", r"database|storage|persistence|schema"),
    ("firmware", r"firmware|embedded|microcontroller"),
]

APPLICATION_TYPES: list[tuple[str, str]] = [
    ("database", r"\b(?:relational\s+)?database\s+(?:for|to|of|that|with|schema|design)|\bschema\s+for\b|\bdistributed database\b|\bdata model\b"),
    ("machine_learning", r"neural network|machine.learning|deep learning|transformer|lstm|\brnn\b|\bcnn\b|recurrent|classifier|reinforcement"),
    ("hardware", r"verilog|vhdl|\brtl\b|fpga|asic|\bfifo\b|\buart\b|chip design|testbench"),
    ("mobile", r"\bandroid\b|\bios app|mobile app"),
    ("website", r"\bweb\s?site\b|\bweb app|landing page|enterprise site"),
    ("api", r"\brest(?:ful)?\s+(?:api|service)|\bapi\b|\bmicroservice|\bbackend\b|\bweb service"),
    ("operating_system", r"operating.system|kernel module|device driver|bootloader"),
    ("embedded", r"embedded|firmware|microcontroller"),
    ("game", r"\bgame\b"),
    ("scientific", r"simulation|numerical|scientific|differential equation|signal processing|time.series|fft|frequency"),
    ("desktop", r"desktop"),
    ("library", r"\blibrary\b|\bpackage\b|\bmodule\b"),
    ("cli", r"command.line|\bcli\b"),
    ("enterprise", r"enterprise|banking|point.of.sale|\berp\b|\bcrm\b"),
    ("application", r"application|\bapp\b|system|platform|engine|tool|program|software"),
]  # fmt: skip

DATABASES = {
    "postgresql": r"postgre(?:s|sql)\b|\bpostgres\b", "mysql": r"\bmysql\b|\bmariadb\b", "sqlite": r"\bsqlite\b", "duckdb": r"\bduckdb\b",
    "redis": r"\bredis\b", "mongodb": r"\bmongo(?:db)?\b", "clickhouse": r"\bclickhouse\b", "sqlserver": r"\bsql server\b|\bmssql\b",
}  # fmt: skip

LOCALES = {
    "english": "en", "polish": "pl", "german": "de", "french": "fr", "spanish": "es", "italian": "it", "portuguese": "pt",
    "dutch": "nl", "chinese": "zh", "japanese": "ja", "korean": "ko", "arabic": "ar", "ukrainian": "uk", "czech": "cs",
}  # fmt: skip

# --------------------------------------------------------------------------- intents

MAKE = r"(?:build|create|write|develop|make|generate|construct|design|implement|produce|scaffold|set\s?up|start|code|program)"
PRODUCT = (r"(?:applications?|apps?|engines?|systems?|web\s?sites?|databases?|librar(?:y|ies)|packages?|apis?|services?|platforms?|tools?|"
           r"networks?|algorithms?|games?|servers?|projects?|programs?|software|compilers?|interpreters?|simulators?|simulations?|models?|"
           r"firmware|drivers?|kernels?|bots?|clis?|backends?|fifos?|processors?|controllers?|schemas?)")  # fmt: skip
PART = (r"(?:modules?|interfaces?|features?|endpoints?|pages?|screens?|tabs?|columns?|fields?|tables?|entit(?:y|ies)|options?|buttons?|"
        r"charts?|reports?|dashboards?|tests?|functions?|class(?:es)?|methods?|commands?|panels?|views?|sections?|components?|support|"
        r"ingestion|connectors?|integrations?)")  # fmt: skip

#: (intent, weight, pattern). The highest total wins; every matched cue is reported with the result.
CUES: list[tuple[str, float, str]] = [
    ("create_project", 2.0, rf"^(?:please\s+|can you\s+|could you\s+|i (?:want|need|would like)(?: you)?(?: to)?\s+)?{MAKE}\b(?:\s+me)?\s+(?:an?|the|some)?\s*(?:[\w+#./-]+\s+){{0,6}}?{PRODUCT}\b"),
    ("create_project", 1.0, r"\bfrom scratch\b|\bnew (?:project|application|app|package|service)\b|\bcomplete (?:android )?(?:application|project|app)\b|from this specification"),
    ("create_project", 2.0, rf"^(?:please\s+)?(?:i|we) (?:want|need|would like|are looking for) (?:an?|some)\s+(?:[\w+#./-]+\s+){{0,5}}?{PRODUCT}\b"),
    ("create_project", 2.0, r"^i(?:'d| would) like an?\b"),
    ("create_project", 1.5, r"^an? [^.?!]+(?:, please|\bplease)\b"),
    ("add_feature", 2.5, r"^(?:please\s+|now\s+|also\s+|can you\s+)*(?:add|include|integrate|extend|introduce|support|connect|attach|incorporate|append)\b"),
    ("add_feature", 2.5, r"^(?:we|i|it|users?|the \w+)\s+(?:also\s+)?(?:needs?|wants?|should|must)\b(?:\s+to)?(?!\s+(?:an?|some)\s+(?:new\s+)?(?:application|app|system|project)\b)"),
    ("add_feature", 2.0, r"^(?:please\s+|now\s+)*(?:let|allow|enable)\b(?! me (?:see|know))"),
    ("add_feature", 1.0, rf"\b(?:to|into) (?:the|this|my|our|it)\b.*$|{PART}\b"),
    ("add_feature", 1.5, r"\bcontaineri[sz]e\b|\bdockeri[sz]e\b|\bkubernetes\b|\bci/?cd\b|\bgithub actions\b"),
    ("optimise", 3.0, r"\b(?:optimi[sz]e|speed(?:ing)?[\s-]?up|accelerate|tune|vectori[sz]e|paralleli[sz]e)\b|\b(?:cut|halve|lower|less|fewer)\b.*\b(?:time|ram|memory|latency|cpu|allocations?)\b|\btoo slow\b|\bmake\b.*\bfaster\b|\b(?:improve|increase|boost)\b.*\b(?:performance|speed|throughput|latency|efficiency)\b|\breduce\b.*\b(?:latency|memory|time|allocations?)\b"),
    ("refactor", 4.0, r"^\s*(?:please\s+)?rename\b.+\b(?:to|as|into)\b"),
    ("refactor", 3.0, r"\b(?:refactor|restructure|modulari[sz]e|de-?duplicate|reorgani[sz]e|clean up|simplify)\b|\bsplit\b.*\binto\b|\b(?:remove|eliminate|extract|merge)\b.*\b(?:duplicat\w+|dead code|repetition)\b|\b(?:rewrite|convert|translate|port|migrate|move)\b.*\b(?:to|in|into)\b"),
    ("refactor", 3.0, r"^make (?:the|this|my) [\w\s-]+? (?:python|rust|go|c|c\+\+|kotlin|java|typescript|julia)\.?$"),
    ("debug", 3.0, r"\bdebug\b|\bfix\b|\btrack down\b|\bhangs?\b|\bfreez(?:es|ing)\b|\bblank (?:screen|page)\b|\bwhy (?:is|does|do|are|did|has)\b|\bmemory leak\b|\bsegmentation fault\b|\bsegfault\b|\bdeadlock\b|\brace condition\b|\bstack ?trace\b|\btraceback\b|\bcrash(?:es|ing|ed)?\b"),
    ("debug", 3.0, r"\b(?:segmentation fault|segfault|stack ?overflow|deadlock|memory error)\b|\b\w*(?:Error|Exception)\b(?! handling)|\bfails?\b(?=\s+(?:with|when|on|if|to)\b)"),
    ("debug", 1.5, r"\b(?:failing|failed|broken|incorrect|wrong|errors?|exception|bug)\b"),
    ("run_tests", 3.5, r"\b(?:run|execute|rerun|re-run|launch)\b.*\btests?\b|\b(?:run|execute) (?:pytest|cargo test|ctest|jest|vitest)\b|\b(?:everything|all)\b.*\bpass(?:es)?\b|\b(?:do|does|are) (?:all |the |our |any )*tests? (?:still )?(?:pass|passing|fail|failing|green)\b|^tests?\b\s*(?:it|this|everything|the project)?\.?$"),
    ("build", 3.5, r"^(?:please\s+)?(?:compile|build|rebuild)\s+(?:it|this|everything|(?:the|this|my)\s+(?:whole\s+)?(?:project|code|repository|repo|application|app|crate))\.?$|\bcompile\b"),
    ("explain", 3.0, r"^(?:please\s+)?(?:explain|describe|walk me through|tell me (?:about|how|what|where)|summari[sz]e)\b|^(?:what|how|where|which)\b"),
    ("review", 3.0, r"\breview\b|\blook (?:over|through|at) the (?:code|repository|repo|project)\b|\barchitectural weakness\w*|\bcode quality\b|\bassess\b|\banaly[sz]e (?:this|the) (?:repo|repository|codebase|code)\b|\btechnical debt\b|\bassessment\b|\b(?:design|architecture|architectural|structural) (?:problems?|issues?|flaws?|smells?)\b"),
    ("security_review", 4.5, r"\bsecurity\b(?!\s+module)|\b(?:sql |command |code )?injection\b|\bxss\b|\bvulnerabilit\w+|\bsecrets?\b|\bsbom\b|\bsoftware bill of materials\b|\bpenetration\b|\bdependency audit\b"),
    ("diagram", 4.0, r"\bdiagrams?\b|\berd\b|\bdependency graph\b|\bdraw\b.*\b(?:architecture|graph|schema)\b|\bvisuali[sz]e the (?:architecture|dependencies)\b"),
    ("export", 4.0, r"\bexport\b|\bdownload\b|\b(?:as|to) an? (?:zip|archive|tarball)\b|\bzip (?:it|the|this|of)\b|\bzip file\b|\bpackage (?:it|the (?:project|source|repository))\b"),
    ("git", 4.0, r"\b(?:feature |new |git )?branch(?:es)?\b|\bcommit(?:s|ted)?\b|\bmerge\b|\brebase\b|\bpull request\b|\bpush\b.*\b(?:remote|origin|github|gitlab|changes)\b|\brelease (?:summary|notes)\b|\btag (?:the|this|a) (?:release|version)\b|\bgit (?:diff|log|status)\b|\bwhat(?:'s| has| have)? (?:been )?changed\b|\bwhat did (?:i|we|you) change\b"),
    ("status", 4.0, r"\b(?:project|development|implementation|test) status\b|^(?:what|how|show|tell|give|report|summari[sz]e)\b.*\b(?:state|status) of (?:the |this |my )?(?:project|work|development|implementation|requirements)\b|\bwhat(?:'s| is) (?:the|its) (?:current )?status\b|\bprogress\b|^status\b|\bwhat (?:is|has been|have you) (?:done|implemented|built|left|outstanding|missing)\b|\bwhat(?:'s| is) (?:still )?(?:left|outstanding|missing)\b|\bwhich requirements\b|\bhow far (?:along|are)\b"),
]  # fmt: skip
