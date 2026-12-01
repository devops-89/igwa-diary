# IGWA (इगवा) — पुलिस केस दैनिकी (Case Diary) एवं मेटाडेटा इंजन

**IGWA** पुलिस सहायता प्रणाली का मुख्य अन्वेषण मॉड्यूल, जो प्रथम सूचना रिपोर्ट (FIR) या हस्तलिखित आवेदन के OCR टेक्स्ट से विधिक मेटाडेटा निष्कर्षित करता है तथा भारतीय दंड कानूनों (BNS / BNSS एवं IPC / CrPC) के तहत आधिकारिक **अनुसूची 47, प्रपत्र संख्या 120 अ (Form 120A)** केस दैनिकी स्वतः तैयार करता है।

---

## 📌 मुख्य विशेषताएं

1. **FIR / OCR मेटाडेटा निष्कर्षण (Metadata Extraction)**:
   - जिला, थाना, कांड संख्या, वर्ष, दिनांक, समय
   - धाराएं (IPC / BNS / विशेष अधिनियम जैसे 21MM(DR) Act, Arms Act, NDPS आदि)
   - घटनास्थल (Place of Occurrence) एवं चौहद्दी (उत्तर, दक्षिण, पूरब, पश्चिम)
   - वादी/सूचक (Complainant) एवं अभियुक्त (Accused) विवरण
   - अनुसंधानकर्ता (IO) का नाम एवं पद (पु०अ०नि० / पु०स०अ०नि० / परि०पु०अ०नि०)
   - जप्ती सूची (Seizure List) एवं वाहन विवरण (इंजन नं०, चेचिस नं०, रजिस्ट्रेशन नं०)
   - अप्राकृतिक मृत्यु (U.D. Case / धारा 194 BNSS) हेतु 9-सूत्रीय मृत्यु समीक्षा रिपोर्ट (Inquest Report)

2. **विधिक केस दैनिकी (Case Diary 01) निर्माण**:
   - न्यायालय एवं पुलिस नियमावली के अनुरूप द्वि-स्तंभीय (2-Column) प्रपत्र 120A प्रारूप
   - क्रमिक पैरा संख्या: `(01)` अनुसंधान भार ग्रहण, `(02)` जप्ती सूची / मृत्यु समीक्षा, `(03)` वादी का पुनः बयान, `(04)` प्रस्थान, `(05)` घटनास्थल निरीक्षण व चौहद्दी, `(06)-(07)` साक्षियों के बयान, `(08)` प्रस्थान, `(09)` थाना वापसी, `(10)` दैनिकी बंद व समर्पण।

3. **BNS / BNSS विधिक ब्रिज (Statutory Crosswalk)**:
   - 1 जुलाई 2024 से लागू नए कानूनों का स्वतः मानचित्रण:
     - चोरी: IPC 379 ➔ **BNS 303(2)**
     - चोरी का माल: IPC 411 ➔ **BNS 317(2)**
     - केस दैनिकी: CrPC 172 ➔ **BNSS 192**
     - गवाह बयान: CrPC 161 ➔ **BNSS 180**
     - सर्च व सीजर वीडियोग्राफी: **BNSS धारा 105**
   - नए पुलिस पदाधिकारियों के लिए प्रत्येक कदम पर कानूनी चेकलिस्ट।

4. **विविध आउटपुट प्रारूप (Multi-Format Support)**:
   - **JSON**: चैटबॉट और फ्रंटएंड ऐप्स के लिए संरचित डेटा।
   - **Markdown**: चैटबॉट चैट स्क्रीन पर तुरंत प्रदर्शित होने योग्य संरचित तालिका।
   - **Print-ready HTML / PDF**: आधिकारिक कोर्ट/थाना प्रिंटआउट हेतु शत-प्रतिशत सटीक प्रपत्र 120A।

---

## 📁 प्रोजेक्ट संरचना

```
igwa/
├── igwa_diary/                   # मुख्य पायथन पैकेज
│   ├── __init__.py               # पैकेज एक्सपोर्ट्स व शॉर्टकट फंक्शन्स
│   ├── models.py                 # Pydantic v2 डेटा मॉडल्स व स्कीमा
│   ├── extractor.py              # नियम-आधारित एवं पैटर्न FIR एक्सट्रैक्टर
│   ├── generator.py              # केस दैनिकी 01 (रेगुलर एवं UD कांड) निर्माता
│   ├── bns_mapper.py             # IPC <-> BNS एवं CrPC <-> BNSS विधिक मैपर
│   ├── llm_client.py             # बहु-मॉडल LLM एक्सट्रैक्टर (Gemini/OpenAI/Groq)
│   ├── formatters/
│   │   ├── html_formatter.py     # प्रपत्र 120A HTML रेंडरर (Jinja2)
│   │   ├── markdown_formatter.py # चैटबॉट मार्कडाउन रेंडरर
│   │   └── pdf_formatter.py      # Headless Chromium HarfBuzz PDF जनरेटर
│   ├── templates/
│   │   └── form_120a_paged.html  # आधिकारिक 2-कॉलम प्रपत्र 120A टेम्पलेट
│   ├── samples/                  # वास्तविक पुलिस केस टेस्ट फाइल्स
│   │   ├── sample_fir_goriyakothi.txt # धोखाधड़ी एवं फर्जी ऋण कांड (BNS 318)
│   │   ├── sample_fir_mining.txt # डुमरिया थाना कांड सं० 46/23 (बालू जब्ती)
│   │   └── sample_fir_ud.txt     # कुढ़नी थाना कांड सं० 04/23 (यू०डी० केस)
│   └── api.py                    # FastAPI REST माइक्रो-सर्विस
├── static/
│   └── app.html                  # इंटरएक्टिव वेब डैशबोर्ड व प्रपत्र 120A पूर्वावलोकन
├── tests/
│   └── test_diary.py             # यूनिट एवं इंटीग्रेशन टेस्ट सूट
├── output/                       # उत्पन्न दैनिकी PDF / HTML
├── run_server.py                 # लोकल / प्रोडक्शन सर्वर रनर
├── run_tunnel.py                 # पब्लिक Ngrok / Cloudflare टनल रनर
├── Dockerfile                    # लिनक्स प्रोडक्शन कंटेनर विथ क्रोमियम
├── docker-compose.yml            # सिंगल-कमांड प्रोडक्शन डिप्लॉयमेंट
└── requirements.txt
```

---

## PDF rendering

All case diary PDFs come from one renderer: headless Chromium (Chrome, Chromium, Edge or Brave) printing
`igwa_diary/templates/form_120a_paged.html` with the fonts in `igwa_diary/assets/fonts`. No network access is
needed to render. There is no fallback renderer: if the form cannot be laid out completely, nothing is published,
the API returns `pdf_status: failed` and `retry_pdf_url` publishes the PDF once the cause is fixed.
The published PDF of a locked diary is reused as it is, including inside the cumulative PDF.
`PDF_RENDER_TIMEOUT` (seconds, default 60) limits one render.

---

## 🚀 Integration Guide & Production REST API

### Production Workflow (Post-OCR App Payload Flow):
```
[App / OCR Team] ──► OCR Metadata Payload ──► IGWA Engine 
                                                  │
                 ┌────────────────────────────────┴──────────────────────────────┐
                 ▼ (Parallel Execution)                                          ▼
     [Task 1: MongoDB Persistence]                             [Task 2: Form 120A Case Diary Generation]
     - Store case in 'cases' collection                        - Generate legal paragraphs (BNSS 192)
     - Multi-lingual structure ({en, hi, org})                 - Generate Chatbot Markdown Table & HTML
     - Get unique case ObjectId (_id)                          - Compile official court PDF (Chromium)   
                 │                                                               │
                 └────────────────────────────────┬──────────────────────────────┘
                                                  ▼
     [Final Diary Persistence & Unique URL Generation]
     - Store diary document in 'case_diaries' collection with unique ObjectId (_id)
     - Store paragraph entries in 'case_diary_entries' collection
     - Generate PDF download URL: /api/download-pdf/{diary_id}
     - Save PDF persistently to disk & cache in-memory
                                                  │
                                                  ▼
     [Flutter / Mobile App] ──► Consumes case_id, diary_id & downloads PDF via download_url
```

---

### App Team & Flutter Integration: Post-OCR Payload Endpoint

#### Primary Python Endpoint: `POST /python/api/process-fir-payload` (or `/python/api/generate-from-fir`)

Accepts OCR metadata payload from the mobile app team. It saves case metadata to MongoDB `cases`, generates the Case Diary 01 in parallel, saves the diary to `case_diaries` and paragraphs to `case_diary_entries`, and returns the unique diary ID and download URL for Flutter.

*(Note: `/python/api/...`, `/api/python/...`, and `/api/...` are all supported for gateway routing).*

**Request (Using the 13 OCR metadata fields):**
```json
{
  "fir Number": "FIR-2026/0122",
  "Police station": "सिगरा",
  "District": "वाराणसी",
  "Case Number": "0122/26",
  "FIR Date": "2026-11-20",
  "Case type": "CRIMINAL",
  "Incident Date": "2026-11-19",
  "Incident location.": "लहुराबीर मार्केट, वाराणसी",
  "legal section": "धारा 303(2) BNS एवं 3(5) BNS",
  "Complaint name": "अजय कुमार",
  "accused persons": ["दीपक शर्मा", "रोहित वर्मा"],
  "fir Document": "https://example.com/scanned_fir.pdf",
  "title": "किराना दुकान में चोरी का मामला",
  "save_to_db": true
}
```

**Response (JSON for Flutter App):**
```json
{
  "success": true,
  "message": "Case metadata saved and case diary generated successfully.",
  "case_id": "6afff117dc0087193b84fdf9",
  "diary_id": "6afff117dc0087193b84fdfa",
  "pdf_download_url": "/python/api/download-pdf/6afff117dc0087193b84fdfa",
  "download_url": "/python/api/download-pdf/6afff117dc0087193b84fdfa",
  "db_saved": true,
  "metadata": { ... },
  "case_diary": {
    "diary_number": "01",
    "entries": [ ... ]
  },
  "markdown": "## 📜 केस दैनिकी (Case Diary)...",
  "html": "<!DOCTYPE html>...",
  "pdf_base64": "JVBERi0xLjQK..."
}
```

#### Flutter PDF Download Endpoint:
* **Endpoint**: `GET /python/api/download-pdf/{diary_id}`
* The Flutter app uses `pdf_download_url` (e.g. `/python/api/download-pdf/6afff117dc0087193b84fdfa`) to download or render the official court-admissible Form 120A PDF.
* Retrieves from in-memory cache, persistent disk storage, or reconstructs automatically on-demand from MongoDB.

#### List Diaries for a Case:
* **Endpoint**: `GET /python/api/case/{case_id}/diaries`
* Returns all diaries and PDF download URLs for a case.

#### Get Diary Details:
* **Endpoint**: `GET /python/api/diary/{diary_id}`
* Returns paragraphs and media attachments for a diary.


---


### Option 1: Direct Python SDK (3 Lines of Code)

```python
from igwa_diary import generate_case_diary, get_diary_markdown, get_diary_pdf, get_diary_html

# 1. Jo OCR text mila use pass karo:
diary = generate_case_diary(raw_ocr_text)

# 2. Chatbot me dikhane ke liye (Markdown 2-Column Table):
chatbot_message = get_diary_markdown(diary)

# 3. Official Court Form 120A PDF generate karo (100% connected Hindi typography):
get_diary_pdf(diary, output_path="output/case_diary.pdf")
```

---

### Option 2: REST API Endpoints (For Chatbot & OCR Team)

Start the server:
```bash
python3 run_server.py
```
* **Swagger Interactive Docs**: `http://localhost:8000/docs`
* **Health Check**: `http://localhost:8000/`

#### 1. Download Official PDF (Direct Binary Download)
* **Endpoint**: `POST /api/generate-pdf`
* **Request**:
```bash
curl -X POST "http://localhost:8000/api/generate-pdf" \
     -H "Content-Type: application/json" \
     -d '{
       "fir_text": "सेवा में, थाना प्रभारी, गोरियाकोठी थाना, जिला – सिवान...",
       "evidence_images": ["https://example.com/weapon.jpg", "data:image/png;base64,..."]
     }' \
     --output "case_diary_120a.pdf"
```
* **Response**: Returns binary `application/pdf` ready to save, view, or send via WhatsApp/Chatbot.

#### 2. Generate Diary JSON + Markdown (One-Shot Endpoint)
* **Endpoint**: `POST /api/generate-from-fir`
* **Request**:
```bash
curl -X POST "http://localhost:8000/api/generate-from-fir" \
     -H "Content-Type: application/json" \
     -d '{"fir_text": "प्रथम इत्तिला रिपोर्ट सं०: 46/23\nथाना: डुमरिया..."}'
```
* **Response**:
```json
{
  "success": true,
  "message": "Case diary generated successfully.",
  "metadata": {
    "police_station": "गोरियाकोठी",
    "district": "सिवान",
    "fir_number": "[कांड सं०]",
    "fir_date": "01/10/2025",
    "acts_and_sections": "318(4)/316(2)/61(2)/3(5) BNS [IPC equivalent: 420/406/120B/34]"
  },
  "case_diary": {
    "diary_number": "01",
    "entries": [ ... ]
  },
  "markdown": "## 📜 केस दैनिकी (Case Diary)...",
  "html": "<!DOCTYPE html>..."
}
```

#### 3. Extract Metadata Only
* **Endpoint**: `POST /api/extract-metadata`
* **Request**: `{"fir_text": "..."}`

#### 4. BNS / BNSS Statutory Crosswalk
* **Endpoint**: `GET /api/bns-crosswalk?acts=379/411`
* **Response**: IPC to BNS 2023 statutory mapping & legal procedure guidance.

---

## ⚙️ Environment Variables (`.env`)

Copy `.env.example` to `.env`:
```bash
cp .env.example .env
```

| Variable | Description | Default |
| :--- | :--- | :--- |
| `LLM_PROVIDER` | LLM service: `gemini`, `openai`, `groq`, `openrouter` | `gemini` |
| `LLM_API_KEY` | Primary API Key for LLM semantic parsing | Optional (falls back to regex) |
| `GEMINI_API_KEY` | Google Gemini API Key | Optional |
| `OPENAI_API_KEY` | OpenAI API Key | Optional |
| `GROQ_API_KEY` | Groq Llama-3 API Key | Optional |
| `HOST` | API host address | `0.0.0.0` |
| `PORT` | API port | `8000` |

---

## 🧪 Unit & Integration Tests

```bash
source .venv/bin/activate
python3 -m unittest tests/test_diary.py
```
All 7/7 tests pass (BNS Statutory Mapping, Dynamic Regex Extraction, PDF Generation, REST API Endpoints, and LLM Fallback Resilience).

