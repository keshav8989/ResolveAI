# ResolveAI

A customer support demo built with LangGraph, LangChain and Groq. Track a sample order, ask questions about a store policy, or start a return. The agent compares a product photo with the catalog and pauses for customer approval before recording a mock return.

[Open the Netlify app](https://resolveai-keshav.netlify.app/). Use **Add API key**, paste a [Groq key](https://console.groq.com/keys) and select **Connect Groq**. Press Send to submit your draft. The first request checks the key with Groq. The same key must have access to both the text and vision models.

## Five-minute demo

1. Before adding a key, ask “What is the return window?” The key form opens and keeps your draft. Connect and send it. Open **policy sources** under the answer to inspect the passages and pages. Open **Activity** to see the steps taken.
2. Select **Add PDF** or drop a text PDF in chat. Ask about something unique to that file. Check the page citation. PDFs must have selectable text, at most 30 pages, 5 MB and 180 chunks. Scans need OCR first.
3. Send **Track ORD102**, then **Track it** in the same chat. The graph remembers the headphones. Try **Track it** in a new chat to see the difference. New AI requests require a key. A direct tracking command and a decision on an existing card run locally.
4. Drop a photo into the chat box, paste one, or click **Attach photo**. Select ORD102 and send. Try the files graphite.jpg and runner.jpg in frontend/public/products to compare a similar item with a different one. JPG, PNG and WebP files up to 8 MB work. The model compares visible features and damage. A photo cannot establish authenticity.
5. Ask **Can I return it?** to check eligibility. Send **Return ORD102** or **Refund it** to start the two steps below. Confirmed orders show their existing request. Try ORD101 for a closed window or ORD103 for an item still in transit. The demo uses delivery days 0 through 7. No payment or shipment takes place.

## Human in the loop

1. Try **Track ORD104**, then **return it**. If you already returned ORD104, try ORD105. For the demo, sample photos are in frontend/public/products. Use g7x.jpg for ORD104, gaming.jpg for ORD105 or graphite.jpg for ORD102.
2. LangGraph checks the order and pauses with `interrupt()` for photo proof. Upload, paste or drop a clear photo and click **Check photo**. Groq compares the selected order's reference photo with your upload. A mismatch, an unclear result or a failed call leaves the request pending. Try another photo or choose **No, cancel**.
3. A likely match resumes the first pause with the comparison report. A second `interrupt()` asks whether to return this item. Only **Yes, return it** registers the mock request. **No, cancel** leaves the order untouched. You can also type **yes** or **no**. A Yes before the photo check never registers a return.
4. Each resume checks the conversation, order and interrupt IDs. The graph uses `Command(resume=...)` in Python and `new Command({resume: ...})` in JavaScript. It rechecks the order before writing. Selecting Yes or No requires no additional AI call. A pending card survives refresh when browser storage is available. Reconnect your key for a new photo check after refresh.
5. The photo and decision appear in the chat. The uploaded image is saved in browser chat storage, while graph checkpoints contain the comparison text. **Activity** displays the steps. This is a visual comparison for a single-user demo. A catalog image or a similar picture can pass. This cannot prove ownership or authenticity.

The two implementations are in ai/agent.py and frontend/browser.js. The local FastAPI endpoint is POST /api/decision. The chat card is in frontend/main.jsx. Run ai/test_demo.py to check the local pause, cancel, replay protection, duplicate requests and order eligibility with simulated Groq calls.

## How it works

The project has one React frontend and a local Python service. The hosted build runs the workflow in the browser so it can work on static Netlify hosting. Both editions share the prompts, sample orders, images and three policy PDFs.

| Part | Local Python | Hosted browser |
| --- | --- | --- |
| Agent and memory | ai/agent.py uses LangGraph with SQLite checkpoints per conversation | frontend/browser.js uses LangGraph JS with MemorySaver and IndexedDB |
| Retrieval | ai/rag.py indexes intact handbook sections, splits uploaded PDF pages with pypdf and LangChain, and searches hashed term vectors with Chroma | PDF.js extracts uploads. LangChain splits them. Built-in passages come from public/policies/index.json. TF-IDF and cosine similarity rank the passages |
| Generation | LangChain ChatGroq | LangChain JS ChatGroq |
| Interface | ai/main.py serves the build and FastAPI routes | frontend/main.jsx handles chat, files, settings and sources |

Groq uses openai/gpt-oss-20b to route free-form questions and expand the search query using recent messages. Retrieval selects up to three matching passages locally. Groq receives those passages with page numbers to generate a cited answer. Product identity uses the active order record. For order-specific returns the graph reads the trusted window rule from Returns.pdf page 1 and compares it to the actual delivery age. A single calculation controls both the message and the mock registration. A return command starts the confirmation flow. The model cannot approve a return. A missing key or a failed API call never triggers a local policy answer. PDF indexing and browsing work independently of the API. Adding a PDF changes the reference material only. The PDF generator writes the window value and passage together. To edit the built-in handbook, install reportlab once, edit ai/build_policies.py, run python ai/build_policies.py, rebuild the frontend and restart the service. The generator verifies every section against the PDF text.

Photo comparison sends the catalog image and uploaded image to qwen/qwen3.8-27b on Groq. Model availability depends on the account. See [Groq vision](https://console.groq.com/docs/vision). To change models, edit frontend/browser.js and rebuild, or use ai/.env for Python.

## Run locally

Install Python 3.12 and Node.js 24 with npm. Clone the repository and open the project directory.

```sh
git clone https://github.com/keshav8989/ResolveAI.git
cd ResolveAI
```

### Windows

1. Make sure the Windows Python launcher and npm are available.
2. Double-click **start-windows.cmd**. It builds the React app and installs Python dependencies on first use. Keep the terminal open, then visit **http://127.0.0.1:8000**.
3. Use the key form, or set GROQ_API_KEY in ai/.env and restart the server. Press Ctrl+C to stop it.

### Manual setup

From the project root, activate a Python 3.12 virtual environment and run these commands.

```sh
npm --prefix frontend ci
npm --prefix frontend run build
cd ai
python -m pip install -r requirements.txt
python test_demo.py
python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

The checks use a temporary database and simulated provider responses. To rebuild the frontend, use Node 24 from the project root.

```sh
cd frontend
npm ci
npm run build
```

Publish the contents of frontend/dist for the static site. Keep the Python server on localhost. It is a single-user demo without authentication.

## Data and keys

Use sample data and a limited test key on a trusted device. Groq receives prompts, selected text, recent context and photos for the relevant requests. Usage may cost money. Keys entered through the form stay in memory until disconnect or refresh. Never commit ai/.env or include a key in the frontend bundle.

Chats and attachments are saved in the browser. When storage is blocked, browser data lasts for the tab session only. The local server also stores uploaded PDFs, vectors and conversation checkpoints under ai/data. Hosted and local chats are separate. Product prices, delivery dates and policies are fictional.
