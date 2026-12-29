/* Tiny i18n layer: English and Arabic, with document direction (LTR / RTL).
   Keys fall back to English, then to the key itself, so a missing string never blanks the UI.
   The model's own output (titles, tool results) stays in its own language — only the interface is translated. */

const EN = {
  "brand": "Qwen workspace",
  "lang.en": "EN",
  "lang.ar": "عربي",
  "lang.switch": "Language",

  "nav.newJob": "New job",
  "nav.yourJobs": "Your jobs",
  "nav.jobsEmpty": "Jobs you start will be listed here.",
  "nav.showJobs": "Show jobs",
  "health.ready": "Ollama is ready. The model loads when a job starts.",

  "compose.title": "What should it do?",
  "compose.kind": "Kind of job",
  "set.headAria": "Model and provider",
  "set.provider": "Provider",
  "set.providerHint": "Where the model runs. “Local Ollama” uses the model on this machine. “OpenAI-compatible API” lets you point at any hosted provider (OpenAI, Groq, Together, OpenRouter, DeepSeek, a local vLLM…) by its address and key.",
  "provider.ollama": "Local Ollama",
  "provider.openai": "OpenAI-compatible API",
  "set.apiKey": "API key",
  "set.apiKeyPh": "Paste your provider key — kept only for this job",
  "set.apiKeyHint": "Needed only for a hosted provider. The key is stored with this job on your machine and is never shown again, put in a web address, or written to the run’s records.",
  "set.model": "Model",
  "set.temp": "Temperature (0 to 2)",
  "set.context": "Context window (tokens)",
  "set.maxout": "Max output (tokens)",
  "set.modelInfo": "Model info",
  "set.checkModel": "Check model",
  "set.refresh": "Refresh",
  "set.runOptionsAria": "Run options",
  "set.sweeps": "Hunting passes",
  "set.sweepsHint": "How many times to go looking before the final report. 1 runs your steps once. Set 3 and, after your steps, it makes two more passes to find different, not-yet-reported problems, then writes one combined report.",
  "set.sweepsNote": "One pass runs your steps once. A higher number keeps hunting for new findings, then writes a single combined report.",
  "set.addStep": "Add a follow-up step",
  "set.start": "Start",
  "set.settings": "Settings",
  "set.goal": "Overall goal, if the steps need context",
  "set.baseUrl": "Ollama address",
  "set.timeout": "Longest wait per answer (hours)",
  "set.maxThinking": "Longest thinking per turn (tokens)",
  "set.maxMinutes": "Time limit for the job (minutes)",
  "set.maxTurns": "Turns per attempt",
  "set.maxToolCalls": "Tools per turn",
  "set.compactAt": "Compact memory when this full (%)",
  "set.maxAttempts": "Attempts per step",
  "set.wholeGpu": "Whole model on the graphics card (fastest)",
  "set.reason": "Reason before acting",
  "set.toolsLegend": "Tools it may use",
  "set.noLimit": "No limit",
  "set.thenStep": "Then, using the result above",
  "set.remove": "Remove",
  "set.stepPlaceholder": "For example: Turn the findings into a one-page summary.",

  "run.time": "Time",
  "run.turns": "Turns",
  "run.tools": "Tools used",
  "run.memory": "Memory in use",
  "run.timeLimit": "Time limit",
  "run.unitMin": "min",
  "run.stop": "Stop",
  "run.continue": "Continue",

  "tab.activity": "Activity",
  "tab.details": "Details",
  "tab.result": "Result",

  "graph.title": "Run graph",
  "graph.flow": "flow",
  "graph.fit": "Fit",
  "graph.zoomIn": "Zoom in",
  "graph.zoomOut": "Zoom out",
  "graph.fitTitle": "Keep the whole map in view",
  "graph.aria": "Map of everything the job did. Use the arrow keys to move between steps.",
  "graph.empty": "The steps appear here, top to bottom, as the job runs.",

  "node.trigger": "start",
  "node.setup": "setup",
  "node.task": "step",
  "node.think": "thinking",
  "node.tool": "action",
  "node.check": "check",
  "node.trim": "compact",
  "node.finish": "result",

  "explain.trigger": "This is where you started the job. Everything after this follows from it.",
  "explain.setup": "Getting ready: loading tools and making sure the model is available.",
  "explain.task": "The model starts on this task. Below is exactly what it was told.",
  "explain.think": "The model read what was new, reasoned about it and chose what to do next.",
  "explain.tool": "The model used a tool. Below is what it asked for and what came back.",
  "explain.check": "The app checked the result with code, without trusting the model’s word.",
  "explain.trim": "The conversation grew long, so older parts were compacted to make room. The task carried on without a break.",
  "explain.finish": "The end of the job.",

  "status.queued": "Waiting",
  "status.running": "Working",
  "status.done": "Finished",
  "status.failed": "Did not succeed",
  "status.blocked": "Needs your help",
  "status.stopped": "Stopped",
  "status.interrupted": "Interrupted",

  "now.waitStart": "Waiting to start",
  "now.working": "Working",
  "now.reading": "Reading what it has so far",
  "now.writing": "Writing",
  "now.thinkNext": "Thinking about what to do next",
  "now.label": "Now",
  "now.onAction": "On this action",
  "now.ready": "Ready",

  "prog.title": "Progress",
  "prog.steps": "{n} steps",
  "prog.waiting": "The steps appear here as the job runs.",
  "tiles.elapsed": "Elapsed",
  "tiles.mem": "Memory",
  "tiles.tools": "Tools",

  "find.title": "Findings so far",
  "find.confirmed": "{n} confirmed",
  "find.none": "No findings reported yet. They appear here as the job confirms them.",
  "ev.title": "Evidence saved",
  "ev.none": "Files the job writes to /work appear here — scans, scripts, screenshots.",
  "sev.critical": "CRIT",
  "sev.high": "HIGH",
  "sev.medium": "MED",
  "sev.low": "LOW",
  "sev.info": "INFO",

  "node.state.running": "live",
  "node.state.problem": "did not succeed",
  "node.result": "Result",
  "node.noResult": "No result yet",

  "detail.choose": "Choose a node on the map, or a line under Activity, to see exactly what went in and what came out.",
  "detail.running": "Happening now",
  "detail.problem": "Ran into a problem",
  "detail.stopped": "Stopped",
  "detail.waiting": "Waiting for the first words…",
  "detail.nothing": "Nothing.",
  "detail.took": "took {time}",
  "live.thinking": "Thinking",
  "live.says": "Says",

  "in.trigger": "What you asked for",
  "in.task": "What it was told",
  "in.think": "What was new to it",
  "in.check": "The result it handed in",
  "in.default": "What went in",
  "out.trigger": "Settings",
  "out.think": "What it thought and decided",
  "out.check": "Verdict",
  "out.default": "What came out",

  "act.now": "now",
  "result.waiting": "The answer appears here when the job is finished. Files show up as soon as they are made.",
  "result.files": "Files",
  "result.risks": "Risks",
  "result.uncertain": "Still uncertain",
  "result.sources": "Sources",
  "result.step": "Step {n}",
  "result.yourAnswer": "Your answer",
  "result.optional": "Anything it should know (optional)",
  "result.continueHint": "It is passed on when you press Continue. To give it a file, copy it into ",
  "report.title": "Official report (PDF)",
  "report.hint": "A professional PDF with a cover, contents, a plain-language summary, the findings, exploitation proof and screenshots. English and Arabic are separate, each complete in its own language.",
  "report.en": "English",
  "report.ar": "العربية",
  "report.building": "Building the PDF… this takes a few seconds.",
  "report.failed": "Could not build the report: ",

  "err.notAnswering": "The app is not answering. Is it still running in the terminal?",
  "err.lostConnection": "Lost the connection to the app. Trying again…",
};

const AR = {
  "brand": "مساحة عمل Qwen",
  "lang.en": "EN",
  "lang.ar": "عربي",
  "lang.switch": "اللغة",

  "nav.newJob": "مهمة جديدة",
  "nav.yourJobs": "مهامك",
  "nav.jobsEmpty": "ستظهر هنا المهام التي تبدؤها.",
  "nav.showJobs": "عرض المهام",
  "health.ready": "‏Ollama جاهز. يُحمَّل النموذج عند بدء المهمة.",

  "compose.title": "ماذا تريده أن ينجز؟",
  "compose.kind": "نوع المهمة",
  "set.headAria": "النموذج والمزوّد",
  "set.provider": "المزوّد",
  "set.providerHint": "مكان تشغيل النموذج. «Ollama المحلي» يستخدم النموذج على هذا الجهاز. «واجهة متوافقة مع OpenAI» تتيح لك توجيهه إلى أي مزوّد مستضاف (OpenAI أو Groq أو Together أو OpenRouter أو DeepSeek أو vLLM محلي…) عبر عنوانه ومفتاحه.",
  "provider.ollama": "‏Ollama المحلي",
  "provider.openai": "واجهة متوافقة مع OpenAI",
  "set.apiKey": "مفتاح الواجهة",
  "set.apiKeyPh": "الصق مفتاح المزوّد — يُحفظ لهذه المهمة فقط",
  "set.apiKeyHint": "مطلوب فقط للمزوّد المستضاف. يُحفظ المفتاح مع هذه المهمة على جهازك، ولا يُعرض مجددًا، ولا يوضع في عنوان ويب، ولا يُكتب في سجلّات التشغيل.",
  "set.model": "النموذج",
  "set.temp": "الحرارة (من 0 إلى 2)",
  "set.context": "نافذة السياق (رموز)",
  "set.maxout": "أقصى إخراج (رموز)",
  "set.modelInfo": "معلومات النموذج",
  "set.checkModel": "فحص النموذج",
  "set.refresh": "تحديث",
  "set.runOptionsAria": "خيارات التشغيل",
  "set.sweeps": "جولات البحث",
  "set.sweepsHint": "كم مرة يبحث قبل التقرير النهائي. الرقم 1 ينفّذ خطواتك مرة واحدة. اضبطه على 3 فينفّذ خطواتك ثم يقوم بجولتين إضافيتين للعثور على مشكلات مختلفة لم يُبلَّغ عنها بعد، ثم يكتب تقريرًا واحدًا مجمّعًا.",
  "set.sweepsNote": "الجولة الواحدة تنفّذ خطواتك مرة واحدة. الرقم الأكبر يواصل البحث عن نتائج جديدة ثم يكتب تقريرًا واحدًا مجمّعًا.",
  "set.addStep": "أضف خطوة تالية",
  "set.start": "ابدأ",
  "set.settings": "إعدادات",
  "set.goal": "الهدف العام، إذا كانت الخطوات تحتاج سياقًا",
  "set.baseUrl": "عنوان Ollama",
  "set.timeout": "أطول انتظار لكل إجابة (ساعات)",
  "set.maxThinking": "أطول تفكير في كل دور (رموز)",
  "set.maxMinutes": "حدّ زمني للمهمة (دقائق)",
  "set.maxTurns": "عدد الأدوار لكل محاولة",
  "set.maxToolCalls": "عدد الأدوات في الدور",
  "set.compactAt": "اضغط الذاكرة عند بلوغ هذه النسبة (%)",
  "set.maxAttempts": "عدد المحاولات لكل خطوة",
  "set.wholeGpu": "النموذج كاملاً على كرت الرسوميات (الأسرع)",
  "set.reason": "فكّر قبل التنفيذ",
  "set.toolsLegend": "الأدوات المسموح باستخدامها",
  "set.noLimit": "بلا حدّ",
  "set.thenStep": "ثم، باستخدام النتيجة أعلاه",
  "set.remove": "إزالة",
  "set.stepPlaceholder": "مثال: حوِّل النتائج إلى ملخّص من صفحة واحدة.",

  "run.time": "الوقت",
  "run.turns": "الأدوار",
  "run.tools": "الأدوات المستخدمة",
  "run.memory": "الذاكرة المستخدمة",
  "run.timeLimit": "الحدّ الزمني",
  "run.unitMin": "دقيقة",
  "run.stop": "إيقاف",
  "run.continue": "متابعة",

  "tab.activity": "النشاط",
  "tab.details": "التفاصيل",
  "tab.result": "النتيجة",

  "graph.title": "مخطّط المسار",
  "graph.flow": "التدفّق",
  "graph.fit": "ملاءمة",
  "graph.zoomIn": "تكبير",
  "graph.zoomOut": "تصغير",
  "graph.fitTitle": "إبقاء المخطّط كاملاً في العرض",
  "graph.aria": "مخطّط لكل ما قامت به المهمة. استخدم مفاتيح الأسهم للتنقّل بين الخطوات.",
  "graph.empty": "تظهر الخطوات هنا، من الأعلى إلى الأسفل، أثناء تشغيل المهمة.",

  "node.trigger": "بداية",
  "node.setup": "تهيئة",
  "node.task": "خطوة",
  "node.think": "تفكير",
  "node.tool": "إجراء",
  "node.check": "تحقّق",
  "node.trim": "ضغط",
  "node.finish": "نتيجة",

  "explain.trigger": "من هنا بدأت المهمة، وكل ما بعده ينبني عليه.",
  "explain.setup": "التهيئة: تحميل الأدوات والتأكد من توفّر النموذج.",
  "explain.task": "يبدأ النموذج هذه الخطوة. في الأسفل ما طُلب منه بالضبط.",
  "explain.think": "قرأ النموذج ما استجدّ، واستدلّ عليه، واختار ما يفعله تاليًا.",
  "explain.tool": "استخدم النموذج أداة. في الأسفل ما طلبه وما عاد إليه.",
  "explain.check": "تحقّق التطبيق من النتيجة بالشيفرة، دون الوثوق بكلام النموذج.",
  "explain.trim": "طالت المحادثة، فضُغطت الأجزاء الأقدم لإفساح المجال، وتابعت المهمة دون انقطاع.",
  "explain.finish": "نهاية المهمة.",

  "status.queued": "في الانتظار",
  "status.running": "يعمل",
  "status.done": "اكتمل",
  "status.failed": "لم ينجح",
  "status.blocked": "يحتاج مساعدتك",
  "status.stopped": "متوقّف",
  "status.interrupted": "مُقاطَع",

  "now.waitStart": "بانتظار البدء",
  "now.working": "يعمل",
  "now.reading": "يقرأ ما لديه حتى الآن",
  "now.writing": "يكتب",
  "now.thinkNext": "يفكّر في الخطوة التالية",
  "now.label": "الآن",
  "now.onAction": "على هذا الإجراء",
  "now.ready": "جاهز",

  "prog.title": "التقدّم",
  "prog.steps": "{n} خطوات",
  "prog.waiting": "تظهر الخطوات هنا أثناء تشغيل المهمة.",
  "tiles.elapsed": "المنقضي",
  "tiles.mem": "الذاكرة",
  "tiles.tools": "الأدوات",

  "find.title": "النتائج حتى الآن",
  "find.confirmed": "{n} مؤكَّدة",
  "find.none": "لا نتائج بعد. تظهر هنا فور تأكيد المهمة لها.",
  "ev.title": "الأدلة المحفوظة",
  "ev.none": "تظهر هنا الملفات التي تكتبها المهمة إلى ‏/work — الفحوص والبرامج ولقطات الشاشة.",
  "sev.critical": "حرجة",
  "sev.high": "عالية",
  "sev.medium": "متوسطة",
  "sev.low": "منخفضة",
  "sev.info": "معلومة",

  "node.state.running": "مباشر",
  "node.state.problem": "لم ينجح",
  "node.result": "النتيجة",
  "node.noResult": "لا نتيجة بعد",

  "detail.choose": "اختر عقدة على المخطّط، أو سطرًا ضمن النشاط، لترى بالضبط ما دخل وما خرج.",
  "detail.running": "يحدث الآن",
  "detail.problem": "واجه مشكلة",
  "detail.stopped": "متوقّف",
  "detail.waiting": "بانتظار أول الكلمات…",
  "detail.nothing": "لا شيء.",
  "detail.took": "استغرق {time}",
  "live.thinking": "تفكير",
  "live.says": "يقول",

  "in.trigger": "ما طلبته",
  "in.task": "ما طُلب منه",
  "in.think": "ما كان جديدًا عليه",
  "in.check": "النتيجة التي قدّمها",
  "in.default": "المُدخَل",
  "out.trigger": "الإعدادات",
  "out.think": "ما فكّر فيه وقرّره",
  "out.check": "الحُكم",
  "out.default": "المُخرَج",

  "act.now": "الآن",
  "result.waiting": "تظهر الإجابة هنا عند انتهاء المهمة. وتظهر الملفات فور إنشائها.",
  "result.files": "الملفات",
  "result.risks": "المخاطر",
  "result.uncertain": "ما زال غير مؤكّد",
  "result.sources": "المصادر",
  "result.step": "الخطوة {n}",
  "result.yourAnswer": "إجابتك",
  "result.optional": "أي معلومة مفيدة له (اختياري)",
  "result.continueHint": "تُمرَّر إليه عند الضغط على متابعة. ولإعطائه ملفًا، انسخه إلى ",
  "report.title": "التقرير الرسمي (PDF)",
  "report.hint": "ملف PDF احترافي يحوي غلافًا وفهرسًا وملخّصًا بلغة بسيطة والنتائج وإثبات الاستغلال ولقطات الشاشة. النسختان الإنجليزية والعربية منفصلتان، كلٌّ كاملة بلغتها.",
  "report.en": "English",
  "report.ar": "العربية",
  "report.building": "يجري إنشاء ملف PDF… يستغرق ثوانٍ قليلة.",
  "report.failed": "تعذّر إنشاء التقرير: ",

  "err.notAnswering": "التطبيق لا يستجيب. هل ما زال يعمل في الطرفية؟",
  "err.lostConnection": "انقطع الاتصال بالتطبيق. تُعاد المحاولة…",
};

const DICT = { en: EN, ar: AR };
const subscribers = [];

let lang = localStorage.getItem("qwen-lang") === "ar" ? "ar" : "en";

export const getLang = () => lang;
export const dir = () => (lang === "ar" ? "rtl" : "ltr");

export function t(key, vars) {
  let text = (DICT[lang] && DICT[lang][key]) ?? EN[key] ?? key;
  if (vars) for (const [name, value] of Object.entries(vars)) text = text.replaceAll(`{${name}}`, value);
  return text;
}

export function applyStatic(root = document) {
  for (const node of root.querySelectorAll("[data-i18n]")) node.textContent = t(node.dataset.i18n);
  for (const node of root.querySelectorAll("[data-i18n-ph]")) node.placeholder = t(node.dataset.i18nPh);
  for (const node of root.querySelectorAll("[data-i18n-aria]")) node.setAttribute("aria-label", t(node.dataset.i18nAria));
  for (const node of root.querySelectorAll("[data-i18n-title]")) node.title = t(node.dataset.i18nTitle);
}

export const onLang = (callback) => subscribers.push(callback);

function render() {
  document.documentElement.lang = lang;
  document.documentElement.dir = dir();
  applyStatic();
  for (const callback of subscribers) callback(lang);
}

export function setLang(next) {
  if (next !== "en" && next !== "ar") return;
  lang = next;
  localStorage.setItem("qwen-lang", next);
  render();
}

export function initLang() {
  document.documentElement.lang = lang;
  document.documentElement.dir = dir();
  applyStatic();
}
