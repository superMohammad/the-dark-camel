---
name: report_template
description: How to fill /work/report.json — the bilingual (English + Arabic) report template the PDF is rendered from; read before writing the final report
---
## Filling the report template (/work/report.json)

You do **not** write the PDF or any prose document. You fill one JSON file, `/work/report.json`, and the workspace
renders it into two official PDFs — one fully English, one fully Arabic. The `report_structure` check reads this file
and returns the exact problems to fix, so fill every field.

### Rules
- **Both languages, always.** Every prose field is an object `{"en": "…", "ar": "…"}`. Write real Arabic in `ar`
  that explains the same thing as `en` — never paste the English into `ar`. The check rejects an `ar` value that has
  no Arabic letters.
- **Keep technical tokens in Latin, in both languages.** Commands, URLs, paths, payloads, header names, parameter
  names, WSTG/OWASP ids, product and version strings stay as-is in `en` and `ar`. The renderer isolates them so they
  read left-to-right inside the Arabic layout — do not transliterate them. Wrap inline code in `` `backticks` `` so it
  renders as code.
- **Plain-language summary.** `summary` and `scope` are a clear, simple story of what was tested and what it means —
  no jargon, short sentences.
- **One finding per confirmed vulnerability.** The number of findings and the per-severity counts must match the
  `vulns_found` and `*_count` values you submit with `submit_result`.
- **Point proof at real files.** `poc` is a path under `/work/pocs`; each `screenshots` entry is a path under `/work`
  (capture them with `browser_screenshot`). The check fails if a referenced file is missing.
- Each finding needs exploitation proof: a `poc` file, or the raw `request` and `response`. Prefer both.

### Skeleton to copy and fill

```json
{
  "target": "http://localhost:3000",
  "scope": {
    "en": "What you were asked to assess, in one or two plain sentences.",
    "ar": "ما طُلب تقييمه، في جملة أو جملتين بلغة بسيطة."
  },
  "summary": {
    "en": "A short story: what was tested, what was found, and why it matters — no jargon.",
    "ar": "قصة قصيرة: ما الذي اختُبر، وما الذي اكتُشف، ولماذا يهم — دون مصطلحات معقّدة."
  },
  "findings": [
    {
      "id": "F1",
      "title": { "en": "Admin config exposed to any user", "ar": "إعدادات المشرف مكشوفة لأي مستخدم" },
      "severity": "critical",
      "wstg": "WSTG-ATHZ-04",
      "owasp": "A01:2021 Broken Access Control",
      "description": {
        "en": "A normal user can read the admin configuration at `/rest/admin/application-configuration`.",
        "ar": "يستطيع مستخدم عادي قراءة إعدادات المشرف عبر `/rest/admin/application-configuration`."
      },
      "impact": {
        "en": "An attacker learns internal settings and secrets they should never see.",
        "ar": "يطّلع المهاجم على إعدادات وأسرار داخلية لا يجب أن يراها إطلاقًا."
      },
      "steps": {
        "en": "1. Log in as a normal user.\n2. Send a GET to `/rest/admin/application-configuration`.\n3. The full config returns with HTTP 200.",
        "ar": "١. سجّل الدخول كمستخدم عادي.\n٢. أرسل طلب GET إلى `/rest/admin/application-configuration`.\n٣. تعود الإعدادات كاملة برمز HTTP 200."
      },
      "request": "GET /rest/admin/application-configuration HTTP/1.1\nHost: localhost:3000\nAuthorization: Bearer <user-token>",
      "response": "HTTP/1.1 200 OK\nContent-Type: application/json\n\n{ \"config\": { ... } }",
      "poc": "pocs/authz_admin_config.sh",
      "screenshots": ["shots/admin_config.png"],
      "remediation": {
        "en": "Enforce a server-side admin role check on this endpoint and deny other roles.",
        "ar": "افرض التحقق من دور المشرف على الخادم لهذه الوجهة وارفض بقية الأدوار."
      }
    }
  ],
  "attack_chains": [
    {
      "en": "Info leak → user token → `/rest/admin/...` → full account takeover.",
      "ar": "تسريب معلومات ← رمز مستخدم ← ‏`/rest/admin/...` ← الاستيلاء الكامل على الحساب."
    }
  ]
}
```

Write the file with `write_file`, then call `submit_result` with counts that match it. If the check returns problems,
fix exactly those fields and submit again.
