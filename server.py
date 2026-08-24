#!/usr/bin/env python3
import base64
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import traceback
import zipfile
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "data" / "app.db"
SCHEMA_PATH = ROOT / "schema.sql"
ENV_PATH = ROOT / ".env"
DOMAINS = [
    "LLM 基础", "Prompt Engineering", "RAG / 知识库", "Agent / Workflow / Tool Calling",
    "AI 产品设计", "AI 产品指标与评估", "AI 成本、延迟、质量权衡", "AI 安全、幻觉、兜底机制",
    "产品经理基础能力", "项目经历与作品集", "行业观点和 AI 热点", "其他"
]

DOMAIN_KEYWORDS = {
    "LLM 基础": ["llm", "大模型", "token", "transformer", "微调", "fine-tuning", "embedding"],
    "Prompt Engineering": ["prompt", "提示词", "few-shot", "system prompt"],
    "RAG / 知识库": ["rag", "知识库", "检索", "向量", "召回", "重排", "chunk"],
    "Agent / Workflow / Tool Calling": ["agent", "workflow", "tool", "工具调用", "function calling", "mcp"],
    "AI 产品设计": ["产品设计", "用户体验", "需求", "场景", "原型", "助手"],
    "AI 产品指标与评估": ["指标", "评估", "evaluation", "满意度", "准确率", "留存", "转化"],
    "AI 成本、延迟、质量权衡": ["成本", "延迟", "latency", "质量", "缓存", "降级"],
    "AI 安全、幻觉、兜底机制": ["幻觉", "安全", "兜底", "风控", "审核", "hallucination"],
    "产品经理基础能力": ["竞品", "prd", "路线图", "优先级", "需求分析"],
    "项目经历与作品集": ["项目", "作品集", "demo", "案例", "复盘", "star"],
    "行业观点和 AI 热点": ["行业", "趋势", "热点", "商业化", "openai", "deepseek"],
}


def now():
    return datetime.now().isoformat(timespec="seconds")


def load_env():
    env = {
        "DEEPSEEK_BASE_URL": "https://api.deepseek.com",
        "DEEPSEEK_MODEL": "deepseek-chat",
        "DEEPSEEK_TEMPERATURE": "0.4",
        "DEEPSEEK_MAX_TOKENS": "1600",
        "HOST": "127.0.0.1",
        "PORT": "8787",
    }
    if ENV_PATH.exists():
        for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            env[key.strip()] = value.strip().strip('"').strip("'")
    env.update({k: v for k, v in os.environ.items() if k.startswith("DEEPSEEK_") or k in ("HOST", "PORT")})
    return env


def save_env(payload):
    current = load_env()
    allowed = ["DEEPSEEK_API_KEY", "DEEPSEEK_BASE_URL", "DEEPSEEK_MODEL", "DEEPSEEK_TEMPERATURE", "DEEPSEEK_MAX_TOKENS", "HOST", "PORT"]
    for key in allowed:
        if key in payload:
            current[key] = str(payload[key]).strip()
    lines = [f"{key}={current.get(key, '')}" for key in allowed]
    ENV_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


def db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    with open(SCHEMA_PATH, "r", encoding="utf-8") as f:
        conn.executescript(f.read())
    ensure_column(conn, "documents", "target_id", "INTEGER")
    ensure_column(conn, "documents", "doc_role", "TEXT")
    ensure_column(conn, "questions", "target_id", "INTEGER")
    ensure_column(conn, "questions", "session_id", "INTEGER")
    ensure_column(conn, "questions", "turn_index", "INTEGER")
    ensure_column(conn, "sessions", "target_id", "INTEGER")
    conn.commit()
    return conn


def ensure_column(conn, table, column, definition):
    columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def classify(text):
    lower = text.lower()
    scores = []
    for domain, words in DOMAIN_KEYWORDS.items():
        scores.append((sum(lower.count(w.lower()) for w in words), domain))
    scores.sort(reverse=True)
    return scores[0][1] if scores and scores[0][0] > 0 else "其他"


def summarize(text, limit=180):
    clean = re.sub(r"\s+", " ", text).strip()
    return clean[:limit] + ("..." if len(clean) > limit else "")


def normalize_question(text):
    clean = re.sub(r"\s+", "", text.lower())
    clean = re.sub(r"[，。！？、；：,.!?;:\"'“”‘’（）()\[\]【】\-—_]", "", clean)
    return clean


def question_tokens(text):
    clean = normalize_question(text)
    words = set(re.findall(r"[a-z0-9]+", clean))
    words.update(clean[i:i + 2] for i in range(max(0, len(clean) - 1)))
    return {w for w in words if w}


def question_similarity(left, right):
    if not left or not right:
        return 0
    a = question_tokens(left)
    b = question_tokens(right)
    if not a or not b:
        return 0
    overlap = len(a & b) / len(a | b)
    contains = normalize_question(left) in normalize_question(right) or normalize_question(right) in normalize_question(left)
    return max(overlap, 0.92 if contains else 0)


def similar_history(question, history, threshold=0.55):
    best = None
    best_score = 0
    for item in history:
        score = question_similarity(question, item["question_text"])
        if score > best_score:
            best = item
            best_score = score
    return best if best and best_score >= threshold else None


def rows_to_dicts(rows):
    return [dict(row) for row in rows]


def read_json(handler):
    length = int(handler.headers.get("Content-Length", 0))
    if length == 0:
        return {}
    return json.loads(handler.rfile.read(length).decode("utf-8"))


def json_response(handler, data, status=200):
    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def load_prompt(name):
    return (ROOT / "prompts" / f"{name}.md").read_text(encoding="utf-8")


def call_deepseek(messages, fallback):
    env = load_env()
    api_key = env.get("DEEPSEEK_API_KEY", "")
    if not api_key:
        return {"ok": False, "content": fallback, "error": "未配置 DEEPSEEK_API_KEY，已使用本地备用结果。"}
    base_url = env.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/")
    url = f"{base_url}/v1/chat/completions"
    payload = {
        "model": env.get("DEEPSEEK_MODEL", "deepseek-chat"),
        "messages": messages,
        "temperature": float(env.get("DEEPSEEK_TEMPERATURE", "0.4") or 0.4),
        "max_tokens": int(env.get("DEEPSEEK_MAX_TOKENS", "1600") or 1600),
    }
    req = Request(url, data=json.dumps(payload).encode("utf-8"), method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", f"Bearer {api_key}")
    try:
        with urlopen(req, timeout=45) as res:
            raw = json.loads(res.read().decode("utf-8"))
            content = raw["choices"][0]["message"]["content"]
            return {"ok": True, "content": content, "error": ""}
    except (HTTPError, URLError, TimeoutError, KeyError, json.JSONDecodeError) as exc:
        return {"ok": False, "content": fallback, "error": f"DeepSeek 调用失败，已使用本地备用结果：{exc}"}


def doc_context(conn, domain="", limit=6):
    if domain:
        rows = conn.execute(
            "SELECT id, title, knowledge_domain, summary FROM documents WHERE target_id IS NULL AND knowledge_domain=? ORDER BY updated_at DESC LIMIT ?",
            (domain, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT id, title, knowledge_domain, summary FROM documents WHERE target_id IS NULL ORDER BY updated_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return "\n".join([f"- [{r['id']}] {r['title']} / {r['knowledge_domain']}: {r['summary']}" for r in rows])


def target_context(conn, target_id):
    target = conn.execute("SELECT * FROM interview_targets WHERE id=?", (target_id,)).fetchone()
    if not target:
        return None, ""
    docs = conn.execute(
        "SELECT doc_role,title,content FROM documents WHERE target_id=? ORDER BY id",
        (target_id,),
    ).fetchall()
    budgets = {"resume": 2200, "jd": 2600, "company": 1400, "project": 3600}
    labels = {"resume": "候选人简历", "jd": "岗位 JD", "company": "公司资料", "project": "候选人项目资料"}
    parts = [
        f"目标公司：{target['company_name']}",
        f"目标岗位：{target['role_title']}",
        f"官网：{target['website_url'] or '未填写'}",
        f"公司补充介绍：{(target['company_intro'] or '')[:1800] or '未填写'}",
    ]
    for row in docs:
        role = row["doc_role"] or "company"
        remaining = budgets.get(role, 1200)
        if remaining <= 0:
            continue
        content = (row["content"] or "")[:remaining]
        budgets[role] = remaining - len(content)
        parts.append(f"\n【{labels.get(role, role)}：{row['title']}】\n{content}")
    return target, "\n".join(parts)


def extract_upload_text(filename, encoded):
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError):
        raise ValueError("文件内容无法解析")
    if len(raw) > 5 * 1024 * 1024:
        raise ValueError("单个文件不能超过 5MB")
    suffix = Path(filename).suffix.lower()
    if suffix in (".txt", ".md", ".csv", ".json"):
        return raw.decode("utf-8", errors="ignore")
    if suffix == ".docx":
        try:
            with zipfile.ZipFile(BytesIO(raw)) as archive:
                xml = archive.read("word/document.xml")
            root = ElementTree.fromstring(xml)
            text = "\n".join(node.text for node in root.iter() if node.tag.endswith("}t") and node.text)
            if text.strip():
                return text
        except (KeyError, zipfile.BadZipFile, ElementTree.ParseError):
            pass
        raise ValueError("DOCX 文本提取失败，请改为粘贴正文")
    if suffix == ".pdf":
        with tempfile.NamedTemporaryFile(suffix=".pdf") as tmp:
            tmp.write(raw)
            tmp.flush()
            result = subprocess.run(
                ["/usr/bin/mdimport", "-t", "-d3", tmp.name],
                capture_output=True, text=True, timeout=20, check=False,
            )
        match = re.search(r'kMDItemTextContent\s*=\s*"(.*?)";', result.stdout, re.S)
        if match:
            text = bytes(match.group(1), "utf-8").decode("unicode_escape", errors="ignore")
            if text.strip():
                return text
        raise ValueError("这份 PDF 未能提取文字，请将正文复制到文本框后保存")
    raise ValueError("当前支持 TXT、MD、CSV、JSON、DOCX 和可提取文字的 PDF")


def fallback_question(domain, question_type):
    bank = {
        "RAG / 知识库": "如果让你设计一个企业知识库问答产品，你会如何权衡召回准确率、回答可信度、成本和响应延迟？",
        "Agent / Workflow / Tool Calling": "一个 AI Agent 在调用工具时频繁出错，你会从产品和技术边界两方面如何定位并改进？",
        "AI 产品指标与评估": "你会如何设计 AI 助手的效果评估体系？请区分离线评估、在线指标和用户反馈。",
        "项目经历与作品集": "请用 1 分钟介绍一个最能证明你 AI PM 能力的项目，并说明你的决策和结果。",
    }
    return bank.get(domain, f"请结合真实产品场景，说明你如何理解「{domain}」在 AI 产品经理工作中的价值和边界？")


def fallback_question_variant(domain, question_type, history):
    used = [normalize_question(item["question_text"]) for item in history]
    bank = {
        "RAG / 知识库": [
            "如果知识库问答经常答非所问，你会怎么拆解是召回、重排、上下文还是生成环节的问题？",
            "企业知识库上线后用户不信任答案，你会设计哪些产品机制来提升可信度？",
            "RAG 产品里，引用溯源、反馈闭环和权限控制分别解决什么问题？",
        ],
        "Agent / Workflow / Tool Calling": [
            "如果一个客服 Agent 经常选错工具，你会如何从流程、权限和评估上改进？",
            "你会如何判断一个场景适合做成 Agent，而不是普通聊天助手或固定工作流？",
        ],
        "AI 产品指标与评估": [
            "AI 助手上线前后，你会分别用哪些离线和在线指标判断它是否可用？",
            "当用户满意度高但准确率一般时，你会如何判断产品是否应该继续放量？",
        ],
        "AI 成本、延迟、质量权衡": [
            "如果模型效果好但响应慢、成本高，你会怎么设计分层策略？",
            "你会如何向业务方解释 AI 产品里质量、成本和延迟之间的取舍？",
        ],
        "项目经历与作品集": [
            "请讲一个你在 AI 项目里做过的关键取舍，为什么这么判断，结果如何？",
            "如果面试官质疑你的 AI 项目只是 Demo，你会如何证明它有真实产品价值？",
        ],
    }
    for candidate in bank.get(domain, []):
        if normalize_question(candidate) not in used:
            return candidate
    return fallback_question(domain, question_type)


def parse_jsonish(text, fallback):
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.S)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                pass
    return fallback


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT / "static"), **kwargs)

    def log_message(self, fmt, *args):
        sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), fmt % args))

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path.startswith("/api/"):
            return self.handle_api_get(parsed.path)
        if parsed.path == "/":
            self.path = "/index.html"
        return super().do_GET()

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path.startswith("/api/"):
            try:
                return self.handle_api_post(parsed.path, read_json(self))
            except Exception as exc:
                traceback.print_exc()
                return json_response(self, {"error": str(exc)}, 500)
        return json_response(self, {"error": "Not found"}, 404)

    def handle_api_get(self, path):
        conn = db()
        try:
            if path == "/api/bootstrap":
                stats = conn.execute(
                    "SELECT (SELECT COUNT(*) FROM documents) docs, (SELECT COUNT(*) FROM questions) questions, "
                    "(SELECT COUNT(*) FROM answers) answers, (SELECT ROUND(AVG(total_score),1) FROM reviews) avg_score"
                ).fetchone()
                due = conn.execute("SELECT COUNT(*) c FROM mistakes WHERE mastery_status!='已掌握' AND date(next_review_at)<=date('now')").fetchone()["c"]
                weak = rows_to_dicts(conn.execute(
                    "SELECT m.knowledge_domain, MIN(r.total_score) min_score FROM mistakes m JOIN reviews r ON m.review_id=r.id "
                    "WHERE m.mastery_status!='已掌握' GROUP BY m.knowledge_domain ORDER BY min_score ASC LIMIT 3"
                ).fetchall())
                return json_response(self, {"domains": DOMAINS, "stats": dict(stats), "due": due, "weak": weak})
            if path == "/api/settings":
                env = load_env()
                return json_response(self, {
                    "baseUrl": env.get("DEEPSEEK_BASE_URL", ""),
                    "model": env.get("DEEPSEEK_MODEL", ""),
                    "temperature": env.get("DEEPSEEK_TEMPERATURE", ""),
                    "maxTokens": env.get("DEEPSEEK_MAX_TOKENS", ""),
                    "hasKey": bool(env.get("DEEPSEEK_API_KEY")),
                })
            if path == "/api/documents":
                rows = conn.execute(
                    "SELECT id, source_type, title, path_or_url, knowledge_domain, summary, updated_at "
                    "FROM documents WHERE target_id IS NULL ORDER BY updated_at DESC"
                ).fetchall()
                return json_response(self, {"documents": rows_to_dicts(rows)})
            if path == "/api/targets":
                rows = conn.execute(
                    "SELECT t.*, GROUP_CONCAT(DISTINCT d.doc_role) document_roles, COUNT(d.id) document_count "
                    "FROM interview_targets t LEFT JOIN documents d ON d.target_id=t.id "
                    "GROUP BY t.id ORDER BY t.is_active DESC, t.updated_at DESC"
                ).fetchall()
                return json_response(self, {"targets": rows_to_dicts(rows)})
            if path == "/api/mistakes":
                rows = conn.execute(
                    "SELECT m.*, q.question_text, a.user_answer, r.total_score, r.missing_points, r.better_answer "
                    "FROM mistakes m JOIN questions q ON m.question_id=q.id JOIN answers a ON m.answer_id=a.id JOIN reviews r ON m.review_id=r.id "
                    "ORDER BY date(m.next_review_at) ASC, r.total_score ASC"
                ).fetchall()
                return json_response(self, {"mistakes": rows_to_dicts(rows)})
            if path == "/api/recent":
                rows = conn.execute(
                    "SELECT q.question_text, q.knowledge_domain, a.user_answer, r.total_score, r.strengths, r.weaknesses, r.created_at "
                    "FROM reviews r JOIN answers a ON r.answer_id=a.id JOIN questions q ON a.question_id=q.id "
                    "ORDER BY r.created_at DESC LIMIT 12"
                ).fetchall()
                return json_response(self, {"reviews": rows_to_dicts(rows)})
            if path == "/api/history":
                rows = conn.execute(
                    "SELECT q.id, q.question_text, q.knowledge_domain, q.question_type, q.created_at, "
                    "a.user_answer, ra.answer_text reference_answer, ra.created_at reference_answer_at, "
                    "r.total_score, r.missing_points, r.better_answer, r.created_at review_at "
                    "FROM questions q "
                    "LEFT JOIN answers a ON a.id=(SELECT id FROM answers WHERE question_id=q.id ORDER BY created_at DESC LIMIT 1) "
                    "LEFT JOIN reference_answers ra ON ra.id=(SELECT id FROM reference_answers WHERE question_id=q.id ORDER BY created_at DESC LIMIT 1) "
                    "LEFT JOIN reviews r ON r.id=(SELECT r2.id FROM reviews r2 JOIN answers a2 ON r2.answer_id=a2.id WHERE a2.question_id=q.id ORDER BY r2.created_at DESC LIMIT 1) "
                    "ORDER BY q.created_at DESC LIMIT 80"
                ).fetchall()
                return json_response(self, {"history": rows_to_dicts(rows)})
            return json_response(self, {"error": "Not found"}, 404)
        finally:
            conn.close()

    def handle_api_post(self, path, payload):
        conn = db()
        try:
            if path == "/api/settings":
                save_env({
                    "DEEPSEEK_API_KEY": payload.get("apiKey", ""),
                    "DEEPSEEK_BASE_URL": payload.get("baseUrl", ""),
                    "DEEPSEEK_MODEL": payload.get("model", ""),
                    "DEEPSEEK_TEMPERATURE": payload.get("temperature", ""),
                    "DEEPSEEK_MAX_TOKENS": payload.get("maxTokens", ""),
                })
                return json_response(self, {"ok": True})
            if path == "/api/documents":
                title = payload.get("title") or "未命名资料"
                content = payload.get("content") or ""
                domain = payload.get("knowledgeDomain") or classify(content + " " + title)
                ts = now()
                cur = conn.execute(
                    "INSERT INTO documents(source_type,title,content,path_or_url,knowledge_domain,summary,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                    (payload.get("sourceType", "manual"), title, content, payload.get("pathOrUrl", ""), domain, summarize(content), ts, ts),
                )
                conn.commit()
                return json_response(self, {"ok": True, "id": cur.lastrowid})
            if path == "/api/targets":
                company = (payload.get("companyName") or "").strip()
                role = (payload.get("roleTitle") or "").strip()
                if not company or not role:
                    return json_response(self, {"error": "请填写公司名称和目标岗位"}, 400)
                ts = now()
                target_id = payload.get("id")
                conn.execute("UPDATE interview_targets SET is_active=0")
                if target_id:
                    conn.execute(
                        "UPDATE interview_targets SET company_name=?,role_title=?,website_url=?,company_intro=?,is_active=1,updated_at=? WHERE id=?",
                        (company, role, payload.get("websiteUrl", ""), payload.get("companyIntro", ""), ts, int(target_id)),
                    )
                    saved_id = int(target_id)
                else:
                    cur = conn.execute(
                        "INSERT INTO interview_targets(company_name,role_title,website_url,company_intro,is_active,created_at,updated_at) VALUES(?,?,?,?,1,?,?)",
                        (company, role, payload.get("websiteUrl", ""), payload.get("companyIntro", ""), ts, ts),
                    )
                    saved_id = cur.lastrowid
                conn.commit()
                return json_response(self, {"ok": True, "id": saved_id})
            if path == "/api/targets/activate":
                target_id = int(payload.get("id"))
                conn.execute("UPDATE interview_targets SET is_active=CASE WHEN id=? THEN 1 ELSE 0 END", (target_id,))
                conn.commit()
                return json_response(self, {"ok": True})
            if path == "/api/target-document":
                target_id = int(payload.get("targetId"))
                role = payload.get("docRole")
                if role not in ("resume", "jd", "company", "project"):
                    return json_response(self, {"error": "资料类型不正确"}, 400)
                filename = payload.get("filename") or "未命名资料.txt"
                content = (payload.get("content") or "").strip()
                if payload.get("base64"):
                    content = extract_upload_text(filename, payload["base64"]).strip()
                if not content:
                    return json_response(self, {"error": "没有读取到资料正文"}, 400)
                if role in ("resume", "jd"):
                    conn.execute("DELETE FROM documents WHERE target_id=? AND doc_role=?", (target_id, role))
                ts = now()
                labels = {"resume": "简历", "jd": "岗位 JD", "company": "公司资料", "project": "项目资料"}
                cur = conn.execute(
                    "INSERT INTO documents(source_type,title,content,path_or_url,knowledge_domain,summary,target_id,doc_role,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?)",
                    ("target", filename or labels[role], content, "", classify(content), summarize(content), target_id, role, ts, ts),
                )
                conn.execute("UPDATE interview_targets SET updated_at=? WHERE id=?", (ts, target_id))
                conn.commit()
                return json_response(self, {"ok": True, "id": cur.lastrowid, "summary": summarize(content)})
            if path == "/api/import-folder":
                folder = Path(payload.get("folder", "")).expanduser()
                if not folder.exists() or not folder.is_dir():
                    return json_response(self, {"error": "目录不存在"}, 400)
                count = 0
                for md in folder.rglob("*.md"):
                    try:
                        text = md.read_text(encoding="utf-8", errors="ignore")
                    except OSError:
                        continue
                    title = md.stem
                    domain = classify(text + " " + title)
                    ts = now()
                    conn.execute(
                        "INSERT INTO documents(source_type,title,content,path_or_url,knowledge_domain,summary,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                        ("obsidian", title, text, str(md), domain, summarize(text), ts, ts),
                    )
                    count += 1
                    if count >= int(payload.get("limit", 80) or 80):
                        break
                conn.commit()
                return json_response(self, {"ok": True, "count": count})
            if path == "/api/question":
                domain = payload.get("domain") or "RAG / 知识库"
                qtype = payload.get("questionType") or "technical"
                prompt = load_prompt("question").replace("{domain}", domain).replace("{question_type}", qtype)
                context = doc_context(conn, domain)
                history = rows_to_dicts(conn.execute(
                    "SELECT id, question_text, knowledge_domain, question_type, created_at FROM questions "
                    "WHERE knowledge_domain=? ORDER BY created_at DESC LIMIT 30",
                    (domain,),
                ).fetchall())
                history_text = "\n".join([f"- {item['question_text']}" for item in history]) or "暂无历史题"
                fallback = fallback_question_variant(domain, qtype, history)
                ai = call_deepseek([
                    {"role": "system", "content": prompt},
                    {"role": "user", "content": f"资料摘要：\n{context or '暂无资料'}\n\n已经问过的题目，必须避开重复或相似表达：\n{history_text}"},
                ], fallback)
                question = ai["content"].strip().strip('"')
                duplicate = similar_history(question, history)
                notice = ai["error"]
                if duplicate:
                    retry_fallback = fallback_question_variant(domain, qtype, history + [{"question_text": question}])
                    retry = call_deepseek([
                        {"role": "system", "content": prompt},
                        {"role": "user", "content": (
                            f"资料摘要：\n{context or '暂无资料'}\n\n"
                            f"这道题与历史题过于相似，不能再问：{duplicate['question_text']}\n"
                            f"刚生成但被判定相似的题：{question}\n"
                            f"请换一个角度，生成一道明显不同的新题。已问过的题目：\n{history_text}"
                        )},
                    ], retry_fallback)
                    retry_question = retry["content"].strip().strip('"')
                    if not similar_history(retry_question, history):
                        question = retry_question
                    else:
                        question = retry_fallback
                    notices = [msg for msg in (notice, retry["error"], "检测到相似历史题，已自动换题。") if msg]
                    notice = " ".join(notices)
                cur = conn.execute(
                    "INSERT INTO questions(question_text,knowledge_domain,question_type,source_ids,created_at) VALUES(?,?,?,?,?)",
                    (question, domain, qtype, "", now()),
                )
                conn.commit()
                return json_response(self, {"ok": True, "question": {"id": cur.lastrowid, "text": question, "domain": domain}, "notice": notice})
            if path == "/api/specialized/start":
                target_id = int(payload.get("targetId"))
                target, context = target_context(conn, target_id)
                if not target:
                    return json_response(self, {"error": "专项岗位不存在"}, 404)
                roles = {row["doc_role"] for row in conn.execute("SELECT doc_role FROM documents WHERE target_id=?", (target_id,))}
                role_labels = {"resume": "简历", "jd": "岗位 JD", "company": "公司资料", "project": "项目资料"}
                available = [label for key, label in role_labels.items() if key in roles]
                missing = [label for key, label in role_labels.items() if key not in roles]
                material_status = (
                    f"当前已有资料：{'、'.join(available) if available else '无上传文件'}；"
                    f"缺少资料：{'、'.join(missing) if missing else '无'}。"
                    "只能依据已有信息提问；信息不足时使用目标岗位常规问题，不要虚构候选人经历。"
                )
                ts = now()
                session = conn.execute(
                    "INSERT INTO sessions(session_type,started_at,target_id) VALUES(?,?,?)",
                    ("specialized", ts, target_id),
                )
                fallback = f"请先用两分钟介绍一下自己，并重点说明你为什么适合{target['company_name']}的{target['role_title']}岗位。"
                ai = call_deepseek([
                    {"role": "system", "content": load_prompt("specialized_interviewer")},
                    {"role": "user", "content": f"资料完整度：{material_status}\n\n岗位资料：\n{context}\n\n这是第一轮，请提出开场问题。"},
                ], fallback)
                question = ai["content"].strip().strip('"')
                qcur = conn.execute(
                    "INSERT INTO questions(question_text,knowledge_domain,question_type,source_ids,target_id,session_id,turn_index,created_at) VALUES(?,?,?,?,?,?,?,?)",
                    (question, "岗位专项", "specialized", "", target_id, session.lastrowid, 1, ts),
                )
                conn.execute(
                    "INSERT INTO session_items(session_id,question_id,order_index) VALUES(?,?,?)",
                    (session.lastrowid, qcur.lastrowid, 1),
                )
                conn.commit()
                return json_response(self, {"ok": True, "sessionId": session.lastrowid, "question": {"id": qcur.lastrowid, "text": question, "turn": 1}, "notice": ai["error"]})
            if path == "/api/specialized/next":
                session_id = int(payload.get("sessionId"))
                question_id = int(payload.get("questionId"))
                mode = payload.get("mode") if payload.get("mode") in ("followup", "new_topic") else "new_topic"
                answer = (payload.get("answer") or "").strip()
                if not answer:
                    return json_response(self, {"error": "请先回答当前问题"}, 400)
                session = conn.execute("SELECT * FROM sessions WHERE id=? AND session_type='specialized'", (session_id,)).fetchone()
                q = conn.execute("SELECT * FROM questions WHERE id=? AND session_id=?", (question_id, session_id)).fetchone()
                if not session or not q or session["ended_at"]:
                    return json_response(self, {"error": "当前专项面试状态无效"}, 400)
                ts = now()
                existing = conn.execute("SELECT id FROM answers WHERE question_id=?", (question_id,)).fetchone()
                if existing:
                    answer_id = existing["id"]
                    conn.execute("UPDATE answers SET user_answer=?,created_at=? WHERE id=?", (answer, ts, answer_id))
                else:
                    answer_id = conn.execute("INSERT INTO answers(question_id,user_answer,created_at) VALUES(?,?,?)", (question_id, answer, ts)).lastrowid
                conn.execute("UPDATE session_items SET answer_id=? WHERE session_id=? AND question_id=?", (answer_id, session_id, question_id))
                target, context = target_context(conn, session["target_id"])
                transcript_rows = conn.execute(
                    "SELECT q.turn_index,q.question_text,q.source_ids,a.user_answer FROM questions q LEFT JOIN answers a ON a.question_id=q.id "
                    "WHERE q.session_id=? ORDER BY q.turn_index",
                    (session_id,),
                ).fetchall()
                transcript = "\n\n".join(
                    f"第{row['turn_index']}轮\n面试官：{row['question_text']}\n候选人：{row['user_answer'] or '未回答'}" for row in transcript_rows
                )
                next_turn = int(q["turn_index"] or 0) + 1
                if mode == "followup":
                    instruction = "用户选择了深挖。请基于最后一轮回答提出一个有价值的追问，但不要重复原问题。"
                    fallback = "你刚才提到的结果和个人贡献分别是什么？请给出一个具体指标，并说明这个指标如何验证。"
                else:
                    instruction = (
                        "用户选择了切换新维度。必须停止深挖上一轮细节，改问一个明显不同的主题。"
                        "优先从尚未考察的简历经历、其他项目、岗位核心能力、AI 产品设计、指标评估、"
                        "跨团队推进、商业判断或目标公司业务场景中选择一个。不要换一种说法重复已问题目。"
                    )
                    topic_fallbacks = [
                        "请换一个不同的项目，讲讲你如何判断需求优先级，以及最终用什么结果验证判断。",
                        f"如果让你为{target['company_name']}设计一个 AI 功能，你会优先选择哪个业务场景，为什么？",
                        "请讲一次你推动跨团队协作但遇到明显阻力的经历，你是如何推进并拿到结果的？",
                        "你如何为一个 AI 产品建立上线前后的评估指标，并判断它是否值得继续投入？",
                        "请讲一个你做错判断或项目效果未达预期的经历，你后来如何复盘和调整？",
                    ]
                    fallback = topic_fallbacks[(next_turn - 2) % len(topic_fallbacks)]
                ai = call_deepseek([
                    {"role": "system", "content": load_prompt("specialized_interviewer")},
                    {"role": "user", "content": f"岗位资料：\n{context}\n\n面试记录：\n{transcript}\n\n下一题要求：{instruction}"},
                ], fallback)
                question = ai["content"].strip().strip('"')
                history = [{"question_text": row["question_text"]} for row in transcript_rows]
                if similar_history(question, history):
                    question = fallback
                qcur = conn.execute(
                    "INSERT INTO questions(question_text,knowledge_domain,question_type,source_ids,target_id,session_id,turn_index,created_at) VALUES(?,?,?,?,?,?,?,?)",
                    (question, "岗位专项", "specialized", mode, session["target_id"], session_id, next_turn, ts),
                )
                conn.execute(
                    "INSERT INTO session_items(session_id,question_id,order_index) VALUES(?,?,?)",
                    (session_id, qcur.lastrowid, next_turn),
                )
                conn.commit()
                return json_response(self, {"ok": True, "question": {"id": qcur.lastrowid, "text": question, "turn": next_turn}, "notice": ai["error"]})
            if path == "/api/specialized/finish":
                session_id = int(payload.get("sessionId"))
                session = conn.execute("SELECT * FROM sessions WHERE id=? AND session_type='specialized'", (session_id,)).fetchone()
                if not session:
                    return json_response(self, {"error": "专项面试不存在"}, 404)
                answer = (payload.get("answer") or "").strip()
                question_id = payload.get("questionId")
                if answer and question_id:
                    qid = int(question_id)
                    existing = conn.execute("SELECT id FROM answers WHERE question_id=?", (qid,)).fetchone()
                    if existing:
                        conn.execute("UPDATE answers SET user_answer=?,created_at=? WHERE id=?", (answer, now(), existing["id"]))
                        answer_id = existing["id"]
                    else:
                        answer_id = conn.execute("INSERT INTO answers(question_id,user_answer,created_at) VALUES(?,?,?)", (qid, answer, now())).lastrowid
                    conn.execute("UPDATE session_items SET answer_id=? WHERE session_id=? AND question_id=?", (answer_id, session_id, qid))
                target, context = target_context(conn, session["target_id"])
                rows = conn.execute(
                    "SELECT q.turn_index,q.question_text,a.user_answer FROM questions q LEFT JOIN answers a ON a.question_id=q.id "
                    "WHERE q.session_id=? ORDER BY q.turn_index",
                    (session_id,),
                ).fetchall()
                answered = [row for row in rows if row["user_answer"]]
                if not answered:
                    return json_response(self, {"error": "至少回答一题后再结束面试"}, 400)
                transcript = "\n\n".join(
                    f"第{row['turn_index']}轮\n面试官：{row['question_text']}\n候选人：{row['user_answer']}" for row in answered
                )
                fallback = {
                    "overall_score": 70, "job_fit": "具备基础匹配度，但岗位证据还不够具体。",
                    "strengths": ["能够回应问题并表达基本产品逻辑"],
                    "gaps": ["量化结果不足", "个人贡献和技术边界不够清楚"],
                    "risk_questions": ["你本人做了什么关键决策？", "项目结果如何量化？", "为什么选择这个方案？"],
                    "improvements": ["用 STAR 结构补齐背景、动作和结果", "每个项目准备两个可核验指标"],
                    "next_focus": "围绕最匹配岗位的项目，练习个人贡献、指标和失败复盘。",
                }
                ai = call_deepseek([
                    {"role": "system", "content": load_prompt("specialized_summary")},
                    {"role": "user", "content": f"岗位资料：\n{context}\n\n完整面试记录：\n{transcript}"},
                ], json.dumps(fallback, ensure_ascii=False))
                summary = parse_jsonish(ai["content"], fallback)
                score = int(summary.get("overall_score", 0) or 0)
                conn.execute("UPDATE sessions SET ended_at=?,overall_score=?,summary=? WHERE id=?", (now(), score, json.dumps(summary, ensure_ascii=False), session_id))
                conn.commit()
                return json_response(self, {"ok": True, "summary": summary, "notice": ai["error"]})
            if path == "/api/answer":
                question_id = int(payload.get("questionId"))
                q = conn.execute("SELECT * FROM questions WHERE id=?", (question_id,)).fetchone()
                if not q:
                    return json_response(self, {"error": "问题不存在"}, 404)
                if q["target_id"]:
                    _, context = target_context(conn, q["target_id"])
                else:
                    context = doc_context(conn, q["knowledge_domain"])
                fallback = (
                    "我会按「场景-方案-指标-风险」回答。先明确目标用户、核心任务和成功标准，避免只讲技术名词。"
                    "方案上说明关键链路和技术边界，比如数据如何进入、模型何时介入、失败时如何处理。"
                    "评估看准确率、完成率、响应时延、成本和用户反馈。"
                    "风险重点补充幻觉、权限、安全和不可控输出，用引用溯源、人工确认、降级策略和日志监控兜底。"
                    "面试时再替换成自己的项目例子，讲清决策、动作和结果。"
                )
                answer_prompt = "specialized_answer" if q["target_id"] else "answer"
                ai = call_deepseek([
                    {"role": "system", "content": load_prompt(answer_prompt)},
                    {"role": "user", "content": f"问题：{q['question_text']}\n知识域：{q['knowledge_domain']}\n资料摘要：\n{context or '暂无资料'}"},
                ], fallback)
                conn.execute(
                    "INSERT INTO reference_answers(question_id,answer_text,provider_ok,notice,created_at) VALUES(?,?,?,?,?)",
                    (question_id, ai["content"], 1 if ai["ok"] else 0, ai["error"], now()),
                )
                conn.commit()
                return json_response(self, {"ok": True, "answer": ai["content"], "notice": ai["error"]})
            if path == "/api/review":
                question_id = int(payload.get("questionId"))
                answer = payload.get("answer", "").strip()
                q = conn.execute("SELECT * FROM questions WHERE id=?", (question_id,)).fetchone()
                if not q or not answer:
                    return json_response(self, {"error": "缺少问题或回答"}, 400)
                fallback_review = {
                    "total_score": 72,
                    "accuracy_score": 70,
                    "structure_score": 68,
                    "product_thinking_score": 72,
                    "ai_understanding_score": 70,
                    "personal_experience_score": 60,
                    "expression_score": 76,
                    "strengths": "能覆盖题目方向，表达有基本逻辑。",
                    "weaknesses": "还缺少清晰框架、指标、边界条件和个人项目证据。",
                    "missing_points": "建议补充评估指标、成本延迟权衡、失败兜底和实际案例。",
                    "follow_up_risks": "面试官可能追问具体指标、落地细节和你本人在项目中的贡献。",
                    "better_answer": "建议用「场景-目标-方案-指标-风险-复盘」结构回答，并穿插一个自己的项目例子。"
                }
                prompt = load_prompt("review")
                ai = call_deepseek([
                    {"role": "system", "content": prompt},
                    {"role": "user", "content": f"问题：{q['question_text']}\n知识域：{q['knowledge_domain']}\n用户回答：{answer}"},
                ], json.dumps(fallback_review, ensure_ascii=False))
                review = parse_jsonish(ai["content"], fallback_review)
                ts = now()
                ans = conn.execute("INSERT INTO answers(question_id,user_answer,created_at) VALUES(?,?,?)", (question_id, answer, ts))
                answer_id = ans.lastrowid
                score = int(review.get("total_score", 0) or 0)
                rev = conn.execute(
                    "INSERT INTO reviews(answer_id,total_score,accuracy_score,structure_score,product_thinking_score,ai_understanding_score,personal_experience_score,expression_score,strengths,weaknesses,missing_points,better_answer,follow_up_risks,raw_json,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        answer_id, score, int(review.get("accuracy_score", 0) or 0), int(review.get("structure_score", 0) or 0),
                        int(review.get("product_thinking_score", 0) or 0), int(review.get("ai_understanding_score", 0) or 0),
                        int(review.get("personal_experience_score", 0) or 0), int(review.get("expression_score", 0) or 0),
                        review.get("strengths", ""), review.get("weaknesses", ""), review.get("missing_points", ""),
                        review.get("better_answer", ""), review.get("follow_up_risks", ""), json.dumps(review, ensure_ascii=False), ts,
                    ),
                )
                review_id = rev.lastrowid
                if score < 90:
                    days = 1 if score < 60 else 3 if score < 80 else 7
                    next_review = (datetime.now() + timedelta(days=days)).date().isoformat()
                    conn.execute(
                        "INSERT INTO mistakes(question_id,answer_id,review_id,knowledge_domain,next_review_at,mastery_status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                        (question_id, answer_id, review_id, q["knowledge_domain"], next_review, "待复习" if score < 80 else "巩固中", ts, ts),
                    )
                conn.commit()
                review["id"] = review_id
                return json_response(self, {"ok": True, "review": review, "notice": ai["error"]})
            if path == "/api/mistakes/master":
                mid = int(payload.get("id"))
                conn.execute("UPDATE mistakes SET mastery_status='已掌握', updated_at=? WHERE id=?", (now(), mid))
                conn.commit()
                return json_response(self, {"ok": True})
            if path in ("/api/radar", "/api/plan"):
                docs = doc_context(conn, "", 12)
                mistakes = rows_to_dicts(conn.execute(
                    "SELECT q.question_text, r.total_score, r.missing_points, q.knowledge_domain FROM reviews r "
                    "JOIN answers a ON r.answer_id=a.id JOIN questions q ON a.question_id=q.id ORDER BY r.created_at DESC LIMIT 10"
                ).fetchall())
                name = "radar" if path == "/api/radar" else "plan"
                fallback = {
                    "radar": {"keywords": ["RAG", "Agent", "评估指标", "成本延迟", "幻觉治理"], "questions": ["如何评估 AI 助手效果？", "如何设计企业知识库问答？"], "requirements": ["AI 技术理解", "产品 case", "指标体系", "项目落地"], "covered": ["已导入资料可覆盖部分主题"], "gaps": ["需要更多个人项目表达和量化指标"], "priority": ["先练 RAG、Agent、评估、项目复盘"], "today": "RAG 产品设计与评估"},
                    "plan": {"theme": "RAG 产品设计与评估", "why": "这是 AI PM 面试高频主题，也容易体现技术理解和产品判断。", "must_answer": ["RAG 解决什么问题？", "如何评估召回和答案质量？", "如何降低幻觉？", "如何权衡成本和延迟？", "如何设计用户反馈？"], "practice": "回答一道企业知识库问答设计题。", "mock": "做 3 轮追问：指标、失败兜底、成本优化。", "review": "优先复习 80 分以下错题。"}
                }[name]
                ai = call_deepseek([
                    {"role": "system", "content": load_prompt(name)},
                    {"role": "user", "content": f"资料摘要：\n{docs}\n\n最近训练和错题：\n{json.dumps(mistakes, ensure_ascii=False)}"},
                ], json.dumps(fallback, ensure_ascii=False))
                return json_response(self, {"ok": True, "result": parse_jsonish(ai["content"], fallback), "notice": ai["error"]})
            return json_response(self, {"error": "Not found"}, 404)
        finally:
            conn.close()


if __name__ == "__main__":
    env = load_env()
    host = env.get("HOST", "127.0.0.1")
    port = int(env.get("PORT", "8787") or 8787)
    db().close()
    print(f"AI PM Interview Coach running at http://{host}:{port}")
    ThreadingHTTPServer((host, port), Handler).serve_forever()
