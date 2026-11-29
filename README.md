# muse-pc-bridge

Cầu nối để **app Muse trên điện thoại** (hoặc bất kỳ AI agent nào gọi được HTTP API) nói chuyện với **AI trên máy tính của bạn**: **Claude Code**, hoặc **bất kỳ model nào có API kiểu OpenAI** (Groq, Gemini, OpenRouter, Cerebras, Ollama… nhiều cái miễn phí), nên không có Claude Code vẫn dùng được. Kèm theo đó là **Telegram** để báo tin, duyệt lệnh và chat trực tiếp với Claude.

*English summary at the bottom.*

```
 Điện thoại                      Máy tính của bạn
┌──────────┐   HTTPS (ngrok /   ┌──────────────────────────────┐
│   Muse   │ ─ cloudflared) ──▶ │ bridge.py  (127.0.0.1:8770)  │
└──────────┘                    │   ├─ /v1/claude ─▶ claude -p │──▶ đọc/sửa file, chạy lệnh
┌──────────┐   Bot API          │   ├─ /v1/files, /v1/logs     │
│ Telegram │ ◀────────────────▶ │   ├─ /v1/exec, /v1/write ─▶ chờ bạn bấm ✅ trên Telegram
└──────────┘  (báo tin, duyệt,  │   └─ /remote (điều khiển Chrome, tuỳ chọn)
               chat với Claude) └──────────────────────────────┘
```

## Làm được gì
- **Muse → Claude Code:** Muse gửi việc, Claude Code trên máy làm rồi trả lời. Claude **nhớ mạch chuyện** giữa các lượt. Việc dài thì Muse nhận mã việc rồi hỏi lại sau.
- **Telegram:**
  - Mỗi lượt Muse ↔ Claude bạn nhận 1 tin báo ngắn.
  - Muse xin chạy lệnh hoặc ghi file ngoài thư mục hộp thư → bạn bấm **✅ Run / ❌ Deny** ngay trong Telegram.
  - Nhắn bot là chat thẳng với Claude Code (phiên riêng, không lẫn với Muse).
  - `/lock` khoá Muse ngay lập tức.
- **Đọc file / log** trong các thư mục bạn cho phép. Key và token tự được che.
- **Điều khiển Chrome bằng tay từ điện thoại** (tuỳ chọn): gửi `/chrome` cho bot, nhận link 15 phút.

## Cần có
- Python 3.9 trở lên (Windows, macOS hoặc Linux).
- **Một trong hai "bộ não":**
  - [Claude Code](https://docs.claude.com/en/docs/claude-code) đã cài và **đã đăng nhập** (gõ `claude -p "hello"` phải chạy được). Mạnh nhất: tự đọc/sửa code, tìm web.
  - **Hoặc** API key của một nhà cung cấp kiểu OpenAI, xem mục [Không có Claude Code?](#không-có-claude-code-dùng-model-miễn-phí).
- Một bot Telegram: nhắn [@BotFather](https://t.me/BotFather), gõ `/newbot`, lấy token.
- Một đường hầm để Muse gọi được vào máy: [ngrok](https://ngrok.com) (có tên miền tĩnh miễn phí, khuyên dùng) hoặc `cloudflared`.

## Cài đặt (5 phút)
1. Tải repo về:
   ```bash
   git clone https://github.com/<user>/muse-pc-bridge.git
   cd muse-pc-bridge
   ```
2. Chạy `start.bat` (Windows) hoặc `./start.sh`. Lần đầu nó tạo `config.json` từ file mẫu.
3. Mở `config.json`, điền:
   - `telegram_bot_token`: token lấy từ BotFather.
   - `owner_name`: tên bạn.
   - `tunnel`: `"ngrok"` và `ngrok_domain` (ví dụ `abc-xyz.ngrok-free.app`). Trước đó chạy `ngrok config add-authtoken ...` một lần.
4. Chạy lại `start.bat`. Nhắn bất kỳ gì cho bot Telegram: bot trả lời **chat id** của bạn. Điền nó vào `telegram_owner_id` rồi chạy lại.
5. Nhắn `/key` cho bot để lấy **link + API key**. Đưa hai thứ đó cho Muse, ví dụ nhắn Muse:
   > Đọc hướng dẫn ở `https://<link>/guide`. Dùng API key `<key>` (header `Authorization: Bearer`). Từ giờ việc cần làm trên máy tính thì gửi qua `/v1/claude`.

   Agent nào hỗ trợ khai báo API theo chuẩn OpenAPI thì dùng thẳng `https://<link>/openapi.json`.

Xong. Nhắn thử bot Telegram một câu, hoặc bảo Muse "hỏi Claude trên máy tính xem có bao nhiêu file trong workspace".

## Không có Claude Code? Dùng model miễn phí
Đặt `"engine": "openai"` trong `config.json` rồi điền 3 dòng:

| Nhà cung cấp | `llm_base_url` | `llm_model` (ví dụ) | Lấy key |
|---|---|---|---|
| Groq (miễn phí, nhanh) | `https://api.groq.com/openai/v1` | `openai/gpt-oss-120b` | console.groq.com |
| Google Gemini (miễn phí) | `https://generativelanguage.googleapis.com/v1beta/openai` | `gemini-flash-latest` | aistudio.google.com |
| OpenRouter (có model `:free`) | `https://openrouter.ai/api/v1` | một model có đuôi `:free` | openrouter.ai |
| Cerebras (miễn phí) | `https://api.cerebras.ai/v1` | `gpt-oss-120b` | cloud.cerebras.ai |
| Ollama (chạy trên máy, không cần key) | `http://localhost:11434/v1` | tên model bạn đã `ollama pull` | — |

```json
"engine": "openai",
"llm_base_url": "https://api.groq.com/openai/v1",
"llm_api_key": "gsk_...",
"llm_model": "openai/gpt-oss-120b"
```

Model được cấp công cụ theo `claude_permission` (tên giữ nguyên cho cả hai engine):
- `readonly`: `list_dir`, `read_file`, `search_files`.
- `edits`: thêm `write_file`.
- `full`: thêm `run_command`.

File chỉ được động tới trong `workdir`. Model nào không hỗ trợ gọi công cụ thì tự chuyển sang chat thường. Model miễn phí yếu hơn Claude Code ở việc lớn nhiều bước, nhưng đủ cho hỏi đáp, đọc/ghi file, tóm tắt. Lịch sử trò chuyện giữ 30 tin gần nhất cho mỗi kênh.

## Cấu hình (`config.json`)
| Khoá | Ý nghĩa |
|---|---|
| `workdir` | Thư mục Claude làm việc (mặc định `./workspace`) |
| `read_dirs` | Thư mục Muse được đọc qua `/v1/files` |
| `auto_write_dirs` | Thư mục "hộp thư": Muse ghi file chữ vào đây **không cần duyệt** |
| `engine` | `claude` (Claude Code) hoặc `openai` (API kiểu OpenAI: điền `llm_base_url`, `llm_api_key`, `llm_model`) |
| `claude_permission` | `readonly` (mặc định: chỉ đọc + tìm web) · `edits` (được sửa file, không chạy lệnh) · `full` (toàn quyền, không hỏi) |
| `claude_model` | Để trống = model mặc định của Claude Code. Ghi tên đầy đủ, ví dụ `claude-opus-5-5` |
| `tunnel` | `none` · `ngrok` · `cloudflared` (cloudflared quick tunnel đổi link mỗi lần chạy) |
| `public_url` | Tự chạy đường hầm riêng thì ghi link vào đây |
| `chrome_remote` | `true` để bật `/chrome`. Cần `pip install websockets` và Chrome chạy với `--remote-debugging-port=9222` |

## ⚠️ Bảo mật — đọc trước khi bật `full`
- Ai có **API key** đều gửi việc cho Claude trên máy bạn được. Đừng dán key vào chỗ công khai. Lộ key thì xoá `api_key` trong `state.json` rồi chạy lại để sinh key mới.
- Ở chế độ `full`, Claude làm **mọi thứ** mà không hỏi. Muse có thể bị nội dung trên web "dụ" ra lệnh (prompt injection). Chỉ bật `full` khi bạn chấp nhận rủi ro này. Lúc cần, bấm `/lock` trên Telegram.
- Bridge chỉ nghe `127.0.0.1`. Ra internet phải đi qua đường hầm.
- Không bao giờ commit `config.json` và `state.json` (đã có trong `.gitignore`).

## API cho agent
Xem `GET /guide` (chữ thường) hoặc `GET /openapi.json`.

| Lệnh | Việc |
|---|---|
| `POST /v1/claude {"text", "new_session"?, "wait"?, "model"?}` | Gửi việc cho Claude. Chờ tối đa `wait` giây (≤110). Chưa xong thì trả `202 {id}` |
| `GET /v1/claude/{id}` | Hỏi lại kết quả: `queued` · `running` · `done` · `error` |
| `GET /v1/files?path=` | Liệt kê thư mục hoặc đọc file chữ |
| `POST /v1/exec`, `POST /v1/write` | Xin chạy lệnh hoặc ghi file. Chờ duyệt trên Telegram |
| `GET /v1/jobs/{id}` | Kết quả lệnh đã duyệt |

## Lệnh Telegram
`/status` `/new` `/newmuse` `/lock` `/unlock` `/key` `/chrome [tên tab]`. Mọi tin nhắn khác được chuyển cho Claude Code.

---

## English summary
**muse-pc-bridge** lets the Muse phone app (or any AI agent that can call an HTTP API) talk to **Claude Code on your computer**, with a **Telegram bot** for notifications, one-tap approvals of shell commands and file writes, and direct chat with Claude.

1. Install Python 3.9+, then **either** Claude Code (logged in) **or** get a key from any OpenAI-compatible provider (Groq, Gemini, OpenRouter, Cerebras: free tiers; or Ollama locally) and set `"engine": "openai"`, `llm_base_url`, `llm_api_key`, `llm_model`. Then create a Telegram bot with @BotFather, set up ngrok (free static domain) or cloudflared.
2. Run `start.bat` / `./start.sh`. It creates `config.json`; fill in `telegram_bot_token`, `tunnel`, `ngrok_domain`.
3. Run again and message your bot. It replies with your chat id; put that in `telegram_owner_id` and restart.
4. Send `/key` to the bot to get the public URL and API key, then give Muse the `/guide` (or `/openapi.json`) link and the key.

`claude_permission` defaults to `readonly`. `edits` allows file edits. `full` skips all permission prompts: only use it if you accept that anyone holding the API key, or a prompt-injected agent, can do anything on your machine. `/lock` in Telegram blocks Muse instantly.

License: MIT.
