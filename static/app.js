const $ = (id) => document.getElementById(id);
let currentQuestion = null;
let domains = [];
let targets = [];
let activeTarget = null;
let specializedSession = null;

const titles = {
  dashboard: ["Dashboard", "先看今天要练什么，再进入主动提问。"],
  docs: ["文档中心", "导入 Obsidian、JD、面经和项目资料，先用关键词分类。"],
  specialized: ["岗位专项", "让 AI 模拟当前公司的面试官，围绕你的简历和岗位要求连续追问。"],
  practice: ["主动提问", "生成问题、输入回答、让 DeepSeek 按真实面试标准评分。"],
  history: ["题目历史", "回看问过的题、模型参考答案、你的回答和评分建议。"],
  mistakes: ["错题本", "低于 90 分会进入复习队列，低于 80 分优先处理。"],
  radar: ["岗位雷达", "用已导入资料和训练记录生成能力缺口。"],
  plan: ["今日学习", "生成 20-30 分钟可完成的当日计划。"],
  settings: ["设置", "配置 DeepSeek OpenAI-compatible API 参数。"],
};

async function api(path, body) {
  const options = body ? {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body),
  } : {};
  let res;
  try {
    res = await fetch(path, options);
  } catch (error) {
    throw new Error("本地服务未运行，请双击“启动面试教练.command”后刷新页面");
  }
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || "请求失败");
  return data;
}

function toast(message) {
  const el = $("toast");
  el.textContent = message;
  el.style.display = "block";
  setTimeout(() => { el.style.display = "none"; }, 3200);
}

function switchView(name) {
  document.querySelectorAll(".view").forEach(v => v.classList.toggle("active", v.id === name));
  document.querySelectorAll(".nav").forEach(b => b.classList.toggle("active", b.dataset.view === name));
  $("pageTitle").textContent = titles[name][0];
  $("pageHint").textContent = titles[name][1];
  if (name === "docs") loadDocuments();
  if (name === "specialized") loadTargets();
  if (name === "history") loadHistory();
  if (name === "mistakes") loadMistakes();
}

function renderKeyValues(data) {
  if (Array.isArray(data)) return `<ul>${data.map(x => `<li>${escapeHtml(x)}</li>`).join("")}</ul>`;
  if (data && typeof data === "object") {
    return Object.entries(data).map(([key, val]) => `
      <div class="item">
        <h3>${escapeHtml(labelOf(key))}</h3>
        <div>${renderKeyValues(val)}</div>
      </div>
    `).join("");
  }
  return `<p>${escapeHtml(String(data ?? ""))}</p>`;
}

function labelOf(key) {
  return ({
    theme: "今日主题", why: "为什么学", must_answer: "必须掌握的问题", practice: "今日练习",
    mock: "模拟面试建议", review: "复习提醒", keywords: "高频关键词", questions: "高频面试问题",
    requirements: "能力要求", covered: "已有覆盖", gaps: "知识缺口", priority: "优先建议", today: "今日训练主题",
    overall_score: "综合得分", job_fit: "岗位匹配判断", strengths: "表现优势", risk_questions: "高风险追问",
    improvements: "改进建议", next_focus: "下一轮重点"
  })[key] || key;
}

function escapeHtml(str) {
  return String(str ?? "").replace(/[&<>"']/g, m => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#039;'}[m]));
}

function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",")[1] || "");
    reader.onerror = () => reject(new Error("文件读取失败"));
    reader.readAsDataURL(file);
  });
}

function renderTarget(target) {
  activeTarget = target || null;
  $("targetCompany").value = target?.company_name || "";
  $("targetRole").value = target?.role_title || "";
  $("targetWebsite").value = target?.website_url || "";
  $("targetIntro").value = target?.company_intro || "";
  $("targetStatus").textContent = target ? `${target.company_name} · ${target.role_title}` : "未配置";
  const roles = new Set((target?.document_roles || "").split(",").filter(Boolean));
  const labels = {resume: "简历", jd: "岗位 JD", company: "公司资料", project: "项目资料"};
  $("targetDocRoles").innerHTML = Object.entries(labels).map(([key, label]) =>
    `<span class="${roles.has(key) ? "" : "missing"}">${roles.has(key) ? "已上传" : "待上传"} · ${label}</span>`
  ).join("");
}

async function loadTargets() {
  const data = await api("/api/targets");
  targets = data.targets;
  $("targetSelect").innerHTML = `<option value="">新建岗位</option>` + targets.map(t =>
    `<option value="${t.id}" ${t.is_active ? "selected" : ""}>${escapeHtml(t.company_name)} · ${escapeHtml(t.role_title)}</option>`
  ).join("");
  renderTarget(targets.find(t => t.is_active) || null);
}

async function bootstrap() {
  const data = await api("/api/bootstrap");
  domains = data.domains;
  $("domainSelect").innerHTML = domains.map(d => `<option>${escapeHtml(d)}</option>`).join("");
  $("docCount").textContent = data.stats.docs || 0;
  $("answerCount").textContent = data.stats.answers || 0;
  $("avgScore").textContent = data.stats.avg_score || "-";
  $("dueCount").textContent = data.due || 0;
  $("weakDomains").innerHTML = data.weak.length
    ? data.weak.map(x => `<span>${escapeHtml(x.knowledge_domain)} ${x.min_score}分</span>`).join("")
    : `<span>暂无低分域</span>`;
  loadRecent();
  loadSettings();
  loadTargets();
}

async function loadSettings() {
  const s = await api("/api/settings");
  $("baseUrl").value = s.baseUrl || "";
  $("model").value = s.model || "";
  $("temperature").value = s.temperature || "";
  $("maxTokens").value = s.maxTokens || "";
  $("settingsStatus").textContent = s.hasKey ? "已检测到 API Key。" : "还没有配置 API Key；未配置时会使用本地备用结果。";
}

async function loadRecent() {
  const data = await api("/api/recent");
  $("recentReviews").innerHTML = data.reviews.length ? data.reviews.map(r => `
    <article class="item">
      <h3>${escapeHtml(r.knowledge_domain)} · ${r.total_score} 分</h3>
      <p>${escapeHtml(r.question_text)}</p>
      <div class="meta"><span>${escapeHtml(r.created_at)}</span></div>
    </article>
  `).join("") : `<p class="muted">还没有训练记录。</p>`;
}

async function loadDocuments() {
  const data = await api("/api/documents");
  $("docStatus").textContent = `${data.documents.length} 篇`;
  $("docList").innerHTML = data.documents.length ? data.documents.map(d => `
    <article class="item">
      <h3>${escapeHtml(d.title)}</h3>
      <p>${escapeHtml(d.summary || "")}</p>
      <div class="meta">
        <span class="pill">${escapeHtml(d.knowledge_domain)}</span>
        <span>${escapeHtml(d.source_type)}</span>
        <span>${escapeHtml(d.updated_at)}</span>
      </div>
    </article>
  `).join("") : `<p class="muted">还没有资料，先粘贴一段 JD 或导入 Obsidian 目录。</p>`;
}

async function loadMistakes() {
  const data = await api("/api/mistakes");
  $("mistakeList").innerHTML = data.mistakes.length ? data.mistakes.map(m => `
    <article class="item">
      <div class="panel-head">
        <h3>${escapeHtml(m.knowledge_domain)} · ${m.total_score} 分</h3>
        <button class="secondary master-btn" data-id="${m.id}">标记掌握</button>
      </div>
      <p><strong>题目：</strong>${escapeHtml(m.question_text)}</p>
      <p><strong>缺口：</strong>${escapeHtml(m.missing_points || "")}</p>
      <p><strong>建议答案：</strong>${escapeHtml(m.better_answer || "")}</p>
      <div class="meta"><span>下次复习：${escapeHtml(m.next_review_at)}</span><span>${escapeHtml(m.mastery_status)}</span></div>
    </article>
  `).join("") : `<p class="muted">暂无错题。</p>`;
  document.querySelectorAll(".master-btn").forEach(btn => btn.onclick = async () => {
    await api("/api/mistakes/master", {id: btn.dataset.id});
    toast("已标记为掌握");
    loadMistakes();
    bootstrap();
  });
}

async function loadHistory() {
  const data = await api("/api/history");
  $("historyList").innerHTML = data.history.length ? data.history.map(h => `
    <article class="item history-item">
      <div class="panel-head">
        <h3>${escapeHtml(h.knowledge_domain)} · ${escapeHtml(h.question_type)}</h3>
        <span class="pill">${h.total_score ? `${escapeHtml(String(h.total_score))} 分` : "未作答"}</span>
      </div>
      <p><strong>题目：</strong>${escapeHtml(h.question_text)}</p>
      ${h.reference_answer ? `<details><summary>模型参考答案</summary><p>${escapeHtml(h.reference_answer)}</p></details>` : ""}
      ${h.user_answer ? `<details><summary>我的回答</summary><p>${escapeHtml(h.user_answer)}</p></details>` : ""}
      ${h.missing_points ? `<details><summary>缺口</summary><p>${escapeHtml(h.missing_points)}</p></details>` : ""}
      ${h.better_answer ? `<details><summary>评分建议答案</summary><p>${escapeHtml(h.better_answer)}</p></details>` : ""}
      <div class="meta">
        <span>${escapeHtml(h.created_at)}</span>
        ${h.reference_answer_at ? `<span>参考答案：${escapeHtml(h.reference_answer_at)}</span>` : ""}
        ${h.review_at ? `<span>最近评分：${escapeHtml(h.review_at)}</span>` : ""}
      </div>
    </article>
  `).join("") : `<p class="muted">还没有题目历史。</p>`;
}

function renderReview(r) {
  $("reviewBox").innerHTML = `
    <div class="item">
      <div class="score">${r.total_score}</div>
      <div class="metrics" style="margin-top:12px">
        <div><span>${r.accuracy_score}</span><small>准确性</small></div>
        <div><span>${r.structure_score}</span><small>结构</small></div>
        <div><span>${r.product_thinking_score}</span><small>产品思维</small></div>
        <div><span>${r.ai_understanding_score}</span><small>AI 理解</small></div>
      </div>
    </div>
    <div class="item"><h3>亮点</h3><p>${escapeHtml(r.strengths || "")}</p></div>
    <div class="item"><h3>主要问题</h3><p>${escapeHtml(r.weaknesses || "")}</p></div>
    <div class="item"><h3>缺失知识点</h3><p>${escapeHtml(r.missing_points || "")}</p></div>
    <div class="item"><h3>追问风险</h3><p>${escapeHtml(r.follow_up_risks || "")}</p></div>
    <div class="item"><h3>更好的回答示例</h3><p>${escapeHtml(r.better_answer || "")}</p></div>
  `;
}

document.addEventListener("click", async (event) => {
  const nav = event.target.closest(".nav");
  if (nav) switchView(nav.dataset.view);
  const jump = event.target.closest("[data-jump]");
  if (jump) switchView(jump.dataset.jump);
});

$("refreshBtn").onclick = bootstrap;
$("saveDocBtn").onclick = async () => {
  await api("/api/documents", {
    title: $("docTitle").value,
    sourceType: $("docSource").value,
    pathOrUrl: $("docPath").value,
    content: $("docContent").value,
  });
  $("docTitle").value = "";
  $("docPath").value = "";
  $("docContent").value = "";
  toast("资料已保存");
  loadDocuments();
  bootstrap();
};
$("importFolderBtn").onclick = async () => {
  const data = await api("/api/import-folder", {folder: $("folderPath").value, limit: $("folderLimit").value});
  toast(`已导入 ${data.count} 篇 Markdown`);
  loadDocuments();
  bootstrap();
};
$("targetSelect").onchange = async () => {
  const target = targets.find(t => String(t.id) === $("targetSelect").value);
  if (!target) return renderTarget(null);
  await api("/api/targets/activate", {id: target.id});
  specializedSession = null;
  renderTarget(target);
};
$("saveTargetBtn").onclick = async () => {
  const data = await api("/api/targets", {
    id: activeTarget?.id,
    companyName: $("targetCompany").value,
    roleTitle: $("targetRole").value,
    websiteUrl: $("targetWebsite").value,
    companyIntro: $("targetIntro").value,
  });
  toast("专项岗位已保存");
  await loadTargets();
  $("targetSelect").value = String(data.id);
};
$("saveTargetDocBtn").onclick = async () => {
  if (!activeTarget) return toast("请先保存公司和目标岗位");
  const file = $("targetDocFile").files[0];
  const pasted = $("targetDocText").value.trim();
  if (!file && !pasted) return toast("请选择文件或粘贴资料正文");
  const payload = {
    targetId: activeTarget.id,
    docRole: $("targetDocRole").value,
    filename: file?.name || `${$("targetDocRole").selectedOptions[0].text}.txt`,
    content: pasted,
  };
  if (file && !pasted) payload.base64 = await fileToBase64(file);
  await api("/api/target-document", payload);
  $("targetDocFile").value = "";
  $("targetDocText").value = "";
  toast("岗位资料已保存");
  loadTargets();
  bootstrap();
};
$("startSpecializedBtn").onclick = async () => {
  if (!activeTarget) return toast("请先保存并选择专项岗位");
  $("specializedQuestion").textContent = "面试官正在准备问题...";
  $("specializedSummary").innerHTML = "";
  $("specializedAnswerBox").innerHTML = "";
  const data = await api("/api/specialized/start", {targetId: activeTarget.id});
  specializedSession = {id: data.sessionId, question: data.question};
  $("specializedQuestion").textContent = data.question.text;
  $("specializedQuestion").classList.remove("empty");
  $("specializedTurn").textContent = `第 ${data.question.turn} 轮`;
  $("specializedAnswer").value = "";
  $("startSpecializedBtn").disabled = true;
  $("nextSpecializedBtn").disabled = false;
  $("followupSpecializedBtn").disabled = false;
  $("sampleSpecializedBtn").disabled = false;
  $("finishSpecializedBtn").disabled = false;
  if (data.notice) toast(data.notice);
};
async function advanceSpecialized(mode) {
  if (!specializedSession) return toast("请先开始专项面试");
  const answer = $("specializedAnswer").value.trim();
  if (!answer) return toast("请先回答当前问题");
  $("specializedQuestion").textContent = mode === "followup"
    ? "面试官正在准备有价值的追问..."
    : "面试官正在切换到新的考察维度...";
  const data = await api("/api/specialized/next", {
    sessionId: specializedSession.id,
    questionId: specializedSession.question.id,
    answer,
    mode,
  });
  specializedSession.question = data.question;
  $("specializedQuestion").textContent = data.question.text;
  $("specializedTurn").textContent = `第 ${data.question.turn} 轮`;
  $("specializedAnswer").value = "";
  $("specializedAnswerBox").innerHTML = "";
  if (data.notice) toast(data.notice);
  loadHistory();
}
$("nextSpecializedBtn").onclick = () => advanceSpecialized("new_topic");
$("followupSpecializedBtn").onclick = () => advanceSpecialized("followup");
$("sampleSpecializedBtn").onclick = async () => {
  if (!specializedSession) return toast("请先开始专项面试");
  $("specializedAnswerBox").innerHTML = `<p class="muted">正在结合你的简历和项目资料生成...</p>`;
  const data = await api("/api/answer", {questionId: specializedSession.question.id});
  $("specializedAnswerBox").innerHTML = `<div class="item"><h3>基于你的经历生成的参考回答</h3><p>${escapeHtml(data.answer || "")}</p></div>`;
  if (data.notice) toast(data.notice);
  loadHistory();
};
$("finishSpecializedBtn").onclick = async () => {
  if (!specializedSession) return toast("当前没有进行中的专项面试");
  $("specializedSummary").innerHTML = `<p class="muted">面试官正在整理综合复盘...</p>`;
  const data = await api("/api/specialized/finish", {
    sessionId: specializedSession.id,
    questionId: specializedSession.question.id,
    answer: $("specializedAnswer").value.trim(),
  });
  $("specializedSummary").innerHTML = renderKeyValues(data.summary);
  $("specializedTurn").textContent = `已结束 · ${data.summary.overall_score || 0} 分`;
  $("startSpecializedBtn").disabled = false;
  $("nextSpecializedBtn").disabled = true;
  $("followupSpecializedBtn").disabled = true;
  $("sampleSpecializedBtn").disabled = true;
  $("finishSpecializedBtn").disabled = true;
  specializedSession = null;
  if (data.notice) toast(data.notice);
  bootstrap();
  loadHistory();
};
$("newQuestionBtn").onclick = async () => {
  $("questionBox").textContent = "生成中...";
  $("sampleAnswerBox").innerHTML = "";
  const data = await api("/api/question", {domain: $("domainSelect").value, questionType: $("questionType").value});
  currentQuestion = data.question;
  $("questionBox").textContent = data.question.text;
  if (data.notice) toast(data.notice);
  loadHistory();
};
$("sampleAnswerBtn").onclick = async () => {
  if (!currentQuestion) return toast("请先生成一个问题");
  $("sampleAnswerBox").innerHTML = `<p class="muted">参考答案生成中...</p>`;
  const data = await api("/api/answer", {questionId: currentQuestion.id});
  $("sampleAnswerBox").innerHTML = `<div class="item"><h3>参考答案</h3><p>${escapeHtml(data.answer || "")}</p></div>`;
  if (data.notice) toast(data.notice);
  loadHistory();
};
$("reviewBtn").onclick = async () => {
  if (!currentQuestion) return toast("请先生成一个问题");
  $("reviewBox").innerHTML = `<p class="muted">评分中...</p>`;
  const data = await api("/api/review", {questionId: currentQuestion.id, answer: $("answerInput").value});
  renderReview(data.review);
  if (data.notice) toast(data.notice);
  bootstrap();
  loadHistory();
};
$("loadMistakesBtn").onclick = loadMistakes;
$("loadHistoryBtn").onclick = loadHistory;
$("radarBtn").onclick = async () => {
  $("radarBox").innerHTML = `<p class="muted">分析中...</p>`;
  const data = await api("/api/radar", {});
  $("radarBox").innerHTML = renderKeyValues(data.result);
  if (data.notice) toast(data.notice);
};
$("planBtn").onclick = async () => {
  $("planBox").innerHTML = `<p class="muted">生成中...</p>`;
  const data = await api("/api/plan", {});
  $("planBox").innerHTML = renderKeyValues(data.result);
  if (data.notice) toast(data.notice);
};
$("saveSettingsBtn").onclick = async () => {
  await api("/api/settings", {
    apiKey: $("apiKey").value,
    baseUrl: $("baseUrl").value,
    model: $("model").value,
    temperature: $("temperature").value,
    maxTokens: $("maxTokens").value,
  });
  $("apiKey").value = "";
  toast("设置已保存到 .env");
  loadSettings();
};

bootstrap().catch(err => toast(err.message));
