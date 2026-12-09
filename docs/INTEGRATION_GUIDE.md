# Euro Agent Chat API: Integration Guide (Web and Flutter)

This guide is for the developers who connect the **website** and the **Flutter app** to the AI consultant
of European IT Institute (currently named **Era / ইরা**). Both clients use the same single endpoint.

```
Website (JavaScript) ─┐
                      ├── HTTPS ──>  POST /api/chat  ──>  Euro Agent (server)  ──>  Gemini
Flutter app ──────────┘
```

Interactive API docs (Swagger) are available at `https://<server>/docs` while `ENABLE_DOCS=1`.

---

## 1. The endpoint

### `POST /api/chat`

Request (`Content-Type: application/json`):

```json
{ "session_id": "3f2b8c1e-5a7d-4c9e-9b1a-0d6e2f4a8b7c", "message": "Python course er fee koto?" }
```

| Field | Rules |
|---|---|
| `session_id` | A random UUID created by the client, **one per chat**. 16 to 64 characters: letters, digits, `-`, `_`. Keep it for the whole conversation, create a new one for "New chat". |
| `message` | The user's text, 1 to 1,000 characters (leading/trailing spaces are trimmed). |

Success (`200`):

```json
{ "reply": "Python Development with Django-র ফি ..." }
```

`reply` is **Markdown text** (see section 4). Era answers in the language the user wrote in (Bangla, Banglish or English).

### Errors

Every error response also contains a ready-to-display `reply` (bilingual), so the simplest client can always show `reply`.

| Status | `error` | Meaning | What the client should do |
|---|---|---|---|
| 400 | `invalid_message` | Empty message | Do not send empty messages |
| 400 | `message_too_long` | More than 1,000 characters | Limit the input field to 1,000 characters |
| 409 | `busy` | The previous message of this chat is still being answered | Disable the send button while waiting |
| 422 | `invalid_session_id` | `session_id` is not valid | Generate a proper UUID |
| 429 | `rate_limited` | Too many messages (per chat or per IP) | Show `reply`; wait `retry_after` seconds (also in the `Retry-After` header) |
| 429 | `capacity_reached` | Daily capacity of the whole service reached | Show `reply` (it contains the contact links) |
| 503 | `unavailable` | The AI is temporarily unavailable | Show `reply`; offer a "Try again" button |

Default limits (the server owner can change them): per chat 10 messages/minute and 100/day, per IP 30/minute
and 500/day.

### `GET /health`

Returns `{"status":"ok","model":"...","sessions":"database|memory"}`. Use it for uptime checks.

### Behaviour to know

- A reply normally takes a few seconds and can take up to about 60 seconds. Set a client timeout of **70 seconds**
  (see the cold-start note below for sleeping hosts).
- There is **no streaming** and **no endpoint to load history**. If the app should show past messages after a restart,
  store the displayed messages locally and reuse the same `session_id`.
- Era cannot submit forms or save phone numbers. When a user wants to enroll, her replies contain WhatsApp and
  e-mail links; make sure those links open correctly (section 4).


### Cold starts (free hosting that sleeps when idle)

On a free plan the server may be asleep after a period without traffic and needs up to about a minute to wake up
(and its in-memory chat history is then lost). To hide this from users:

1. When the chat opens, immediately call `GET /health` (a harmless request that wakes the server).
2. Show "Connecting..." until it answers, with a timeout of about 90 seconds.
3. Use a timeout of about 100 seconds for the first message after a long idle period.
4. If a chat reply says nothing is remembered (history lost), simply continue; start a new `session_id` if errors persist.

```js
async function warmUp() {
  try { await fetch(`${API}/health`, { signal: AbortSignal.timeout(90_000) }); return true; }
  catch { return false; }
}
```

```dart
Future<bool> warmUp(String baseUrl) async {
  try {
    final res = await http.get(Uri.parse('$baseUrl/health')).timeout(const Duration(seconds: 90));
    return res.statusCode == 200;
  } catch (_) {
    return false;
  }
}
```

---

## 2. Web (JavaScript)

The browser origin of your site must be listed in the server's `ALLOWED_ORIGINS` (CORS). Add
`http://localhost:3000` (or your dev port) there while developing.

```js
const API = "https://<server>";               // no trailing slash
const KEY = "euro_agent_session_id";

function sessionId() {
  let id = sessionStorage.getItem(KEY);
  if (!id) { id = crypto.randomUUID(); sessionStorage.setItem(KEY, id); }
  return id;
}
function newChat() { sessionStorage.removeItem(KEY); }

async function askAssistant(message) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 70_000);
  try {
    const res = await fetch(`${API}/api/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sessionId(), message }),
      signal: controller.signal,
    });
    const body = await res.json().catch(() => ({}));
    return { ok: res.ok, status: res.status, reply: body.reply ?? "", retryAfter: body.retry_after };
  } catch (e) {
    return { ok: false, status: 0, reply: "Network problem. Please try again.", retryAfter: null };
  } finally {
    clearTimeout(timer);
  }
}
```

Render the reply safely (Markdown, then sanitize, because the text is not trusted HTML):

```html
<script src="https://cdn.jsdelivr.net/npm/marked/marked.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/dompurify/dist/purify.min.js"></script>
<script>
  DOMPurify.addHook("afterSanitizeAttributes", (node) => {
    if (node.tagName === "A") { node.setAttribute("target", "_blank"); node.setAttribute("rel", "noopener noreferrer"); }
  });
  const html = DOMPurify.sanitize(marked.parse(reply));
</script>
```

Pin exact library versions in production. Never insert `reply` with `innerHTML` without sanitizing.

---

## 3. Flutter (Dart)

Packages: `http`, `uuid`, `flutter_markdown`, `url_launcher` (follow each package's Android/iOS setup, in particular
the `url_launcher` configuration needed to open `https:` and `mailto:` links).

```dart
import 'dart:async';
import 'dart:convert';
import 'package:http/http.dart' as http;
import 'package:uuid/uuid.dart';

class ChatReply {
  final String text;
  final bool ok;
  final int? retryAfter;
  ChatReply(this.text, {required this.ok, this.retryAfter});
}

class EuroAgentClient {
  EuroAgentClient(this.baseUrl);
  final String baseUrl;                       // e.g. https://api.example.com
  String _sessionId = const Uuid().v4();

  void newChat() => _sessionId = const Uuid().v4();

  Future<ChatReply> send(String message) async {
    try {
      final res = await http
          .post(
            Uri.parse('$baseUrl/api/chat'),
            headers: {'Content-Type': 'application/json'},
            body: jsonEncode({'session_id': _sessionId, 'message': message}),
          )
          .timeout(const Duration(seconds: 70));
      // Decode bytes as UTF-8 so Bangla text is not garbled.
      final body = jsonDecode(utf8.decode(res.bodyBytes)) as Map<String, dynamic>;
      return ChatReply(
        (body['reply'] ?? '') as String,
        ok: res.statusCode == 200,
        retryAfter: body['retry_after'] as int?,
      );
    } on TimeoutException {
      return ChatReply('Request timed out. Please try again.', ok: false);
    } catch (_) {
      return ChatReply('Network problem. Please try again.', ok: false);
    }
  }
}
```

Show a reply with working links:

```dart
import 'package:flutter_markdown/flutter_markdown.dart';
import 'package:url_launcher/url_launcher.dart';

MarkdownBody(
  data: reply.text,
  onTapLink: (text, href, title) {
    if (href != null) launchUrl(Uri.parse(href), mode: LaunchMode.externalApplication);
  },
)
```

Mobile networks: many users can share one public IP, which is why the server's per-IP limits are higher than the
per-chat limits. Do not retry automatically in a loop; wait for `retryAfter` or let the user tap "Try again".

---

## 4. Showing replies (Markdown)

Replies use a small Markdown subset: `**bold**`, bullet lists, links `[text](https://...)`, `mailto:` links and emoji.
Typical fallback reply:

```
এই বিষয়ে আমার কাছে নির্দিষ্ট তথ্য নেই। আমাদের সাপোর্ট টিম আপনাকে সঠিক তথ্য দিতে পারবে:
- 💬 [WhatsApp-এ মেসেজ করুন / Chat on WhatsApp](https://wa.me/...)
- 📧 [ইমেইল করুন / Send an Email](mailto:...)
```

Links must be tappable and open outside the chat (WhatsApp app / browser, mail app).

---

## 5. UX checklist

- Show a typing indicator while waiting; disable the send button until the reply arrives (the server answers `409` if a second message is sent too early).
- Limit the input to 1,000 characters.
- Always display `reply` for non-200 responses.
- Provide "New chat" (new `session_id`).
- Mention that Era (ইরা) is an AI assistant and that important details (fees, offers) should be confirmed with the admission team.
- Support Bangla and English text input and display (UTF-8, fonts that include Bengali glyphs).

## 6. Security and privacy

- **Never** put the Gemini API key in the website or the app. Only the server holds it.
- Use HTTPS only. Generate `session_id` with a cryptographically random UUID; never reuse one across users.
- The session id is the only thing that identifies a chat, so treat it like a password (do not put it in URLs or logs).
- Messages are processed by Google's Gemini API. Do not ask users for passwords, OTPs, card numbers or similar data (Era is instructed to refuse them).
- Do not log message contents on the client or in analytics without a privacy review.
- Rate limits protect against abuse, they are not authentication. Stronger options for later: Firebase App Check / Play Integrity (app) and a bot challenge such as reCAPTCHA or Turnstile (web).

## 7. Quick test with curl

```
curl -X POST https://<server>/api/chat \
  -H "Content-Type: application/json" \
  -d '{"session_id":"test-session-0123456789","message":"Python course er fee koto?"}'
```

Suggested manual test messages:

| Message | Expected |
|---|---|
| `Python course er fee koto?` | Bangla reply with the fee |
| `Is there a discount for two courses?` | English reply |
| `Node.js course fee?` | Looks up the website, or shows contact links |
| `Who is the president of the USA?` | Politely declines, steers back to courses |
| Send 11 messages within a minute | `429` with `retry_after` |
