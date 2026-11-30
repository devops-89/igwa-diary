# IGWA Database Analysis

Checked on 28 Nov 2026 from the source code and a read-only look at the live database. Nothing in the database was changed.

## 1. Overview

- **Database:** MongoDB 8.0 (Atlas), database `Igwa`. It is a document (NoSQL) database.
- **Size:** about 93 KB of data. This is a good time to change the structure, because migration is cheap.
- **Schema validation:** none on any collection. MongoDB accepts any shape of data.
- **Foreign keys:** MongoDB does not enforce them. All relations are held together by application code.
- **Transactions:** the Python code uses none.

| Collection | Docs | Used by this Python code | Stores |
|---|---|---|---|
| `cases` | 1 | Yes | FIR / case details |
| `case_diaries` | 2 | Yes | One diary per case per date |
| `case_diary_entries` | 5 | Yes | Paragraphs of a diary |
| `evidences` | 0 | Yes | Metadata of uploaded files |
| `chat_histories` | 0 | Yes | Chat messages per case |
| `users` | 12 | No (ID reference only) | Login accounts |
| `user_profiles` | 8 | No | Officer rank, station, badge |
| `otps` | 14 | No | Login OTPs |
| `conversations` | 4 | No | AI chat threads |
| `messages` | 14 | No | AI chat messages |
| `feedbacks` | 9 | No | User feedback |

The collections marked "No" are probably written by other services (the code refers to a NestJS backend).

## 2. Relations

```mermaid
erDiagram
    users ||--o| user_profiles : "userProfile / userId"
    users ||--o{ cases : "assignedTo, assignedBy"
    users ||--o{ conversations : "user_id"
    users ||--o{ feedbacks : "userId, user"
    conversations ||--o{ messages : "conversation_id"
    cases ||--o{ case_diaries : "caseId, case"
    case_diaries ||--o{ case_diary_entries : "caseDiaryId, caseDiary"
    cases ||--o{ case_diary_entries : "caseId"
    cases ||--o{ evidences : "caseId"
    case_diaries |o--o{ evidences : "diaryId"
    case_diary_entries }o--o{ evidences : "evidenceIds"
    cases ||--o{ chat_histories : "caseId"
```

`otps` has no ID link. It is matched to a user by phone or email.

| Relation | Type | Stored as |
|---|---|---|
| user ↔ profile | 1:1 | ID on both sides. The 1:1 rule is not enforced by a unique index. |
| case → diaries | 1:N | Reference in child |
| diary → entries | 1:N | Reference in child |
| entry ↔ evidence | M:N | Array of ID strings in the entry, plus a copy of url, type and filename in `supportedUrls` |
| evidence → entry | N:1 | `entryId`, only set if the upload request sends it |
| conversation → messages | 1:N | Reference in child |
| diary → audit log, signature | embedded | Inside the diary document |
| entry → edit history | embedded | Inside the entry document |

**Current integrity:** no broken references and no duplicates were found in the data checked. One conversation has a `message_count` that does not match its real number of messages.

## 3. How data is stored

### cases (about 6.8 KB per document)
`_id`, `status`, `caseType`, `firNumber`, `firDate`, `incidentDate`, `legalSections` (one string), `firDocument`, `assignedTo` + `assignedToId`, `assignedBy` + `assignedById`, `assignedAt`, `createdAt`, `updatedAt`, `deletedAt`, `__v`.

- `title`, `policeStation`, `district`, `firRegisteredBy`, `incidentLocation`, `casePreview` are `{en, hi, org}` objects.
- `accusedPersons` is `{en: [], hi: [], org: []}`.
- `rawFirMetadata` is a second full copy of the case data.

### case_diaries (about 1 KB)
`_id`, `caseId` + `case`, `diaryNo`, `diaryDate` (string), `openingStatement {en,hi,org}`, `createdById` + `createdByUser`, `status` + `isLocked`, `lockedAt`, `lockedById`, `lockingSignature`, `auditLog[]`, `pdfUrl` + `downloadUrl`, `pdfPath`, timestamps.

### case_diary_entries (about 3 KB, largest 10 KB)
`_id`, `caseId`, `caseDiaryId` + `caseDiary`, `entryNumber`, `paraNumber` (string such as `(01)`), `title`, `entryText {en,hi,org}`, `category`, `actionLocation`, `activityDate` (string), `activityTime` (string), `supportedUrls[]`, `evidenceIds[]`, `history[]`, timestamps.

### evidences (from code; collection is empty)
`evidenceId`, `caseId`, `diaryId`, `entryId`, `storedFilename`, `originalFilename`, `mimeType`, `category`, `sizeBytes`, `url`, `localPath`, `uploadedById`, `uploadedAt`.

### Files
PDFs and evidence files are not in MongoDB. They are on the server disk (`output/`) and optionally in Vercel Blob. The database holds only paths and URLs.

## 4. Keys

### Primary key
Every collection uses `_id` (ObjectId, created automatically, always unique).

### Reference keys (logical foreign keys)

| Field | Type | Points to |
|---|---|---|
| `case_diaries.caseId` / `.case` | string / ObjectId | `cases._id` |
| `case_diary_entries.caseDiaryId` / `.caseDiary` | string / ObjectId | `case_diaries._id` |
| `case_diary_entries.caseId` | string | `cases._id` |
| `cases.assignedToId` / `.assignedTo` | string / ObjectId | `users._id` |
| `evidences.caseId`, `diaryId`, `entryId` | string | case, diary, entry |
| `chat_histories.caseId`, `userId` | string | case, user |
| `messages.conversation_id` | ObjectId | `conversations._id` |
| `conversations.user_id` | string | `users._id` |

The same link is often stored twice with two different types. The Python code queries the string field.

### Candidate / business keys
`evidences.evidenceId` (`EVD-{case}-{date}-{seq}`), `(caseId, diaryNo)`, `(caseId, paraNumber)`, `(caseDiaryId, entryNumber)`, FIR number + police station + district + year. **None of these is enforced by a unique index.**

### Indexes present

| Collection | Indexes besides `_id` |
|---|---|
| `cases` | `firNumber`, `assignedToId`, `assignedById` |
| `case_diaries` | `caseId`, `createdById` |
| `case_diary_entries` | `caseDiaryId` |
| `evidences`, `chat_histories` | none |
| `users` | unique (partial): `email`, `username`, `phone` |
| `user_profiles` | `userId`, `badgeNumber` |
| `otps` | `email`, `phone` |
| `conversations` | `(user_id, is_deleted, last_message_at, _id)`, unique `(user_id, creation_request_id)` |
| `messages` | unique `(conversation_id, sequence_number)`, unique `(conversation_id, role, request_id)`, two more |
| `feedbacks` | `userId`, `(userId, createdAt)`, `(email, createdAt)`, `status`, `developerStatus` |

## 5. Problems found

### Critical: security

1. **Database password is written in the code** (`igwa_diary/database.py:23`) and in `.env.example`.
2. **The database user has the `atlasAdmin` role.** Anyone with that password controls the whole cluster.
3. **No authentication on any API endpoint**, and CORS allows every origin (`api.py:109`). Anyone who can reach the server can read cases, edit entries and lock diaries.
4. **OTPs are stored as plain digits** and never removed (all 14 are expired; no TTL index).
5. **Officer identity is whatever the client sends** (`locked_by`, `officer_name`, `updated_by`), so the lock signature proves nothing.

### Critical: data loss or wrong data

6. **A case is matched by FIR number only** (`database.py:425-434`). Two police stations with FIR `675/25` share one record, and the second overwrites the first. The update also resets status to `ASSIGNED` and clears `deletedAt`.
7. **Resubmitting the same FIR creates another Diary No. 1** (`api.py:285-292`).
8. **A locked diary's PDF can change.** It is rebuilt from the current case document (`database.py:1296`), which can be overwritten (problem 6).
9. **Evidence uploaded to Vercel Blob is treated as PDF.** Images, audio and video get `.pdf` appended and `application/pdf` content type (`storage.py:55-67`). The upload is also public to anyone with the URL.
10. **Tests run against the live database** and delete records afterwards. Combined with problem 6, a test FIR number that matches a real case would overwrite and then delete it.

### High: consistency

11. **Race conditions.** Diary number, paragraph number and evidence ID are computed as "max or count, then +1" with no unique index. Two simultaneous requests can get the same number.
12. **Lock check and write are separate steps.** An edit can land after a diary is locked.
13. **No transactions.** A diary can be saved without its entries, and the closure paragraph can be added without the lock.
14. **`diary_id` is ignored** by `POST /diary/{diary_id}/progress`; the entry goes to today's diary (`api.py:595-605`).
15. **Evidence is not checked against the case.** An entry update can attach evidence belonging to another case (`database.py:1022`).
16. **`pdfUrl` is not updated** after new progress or locking, so a Blob URL keeps showing the first version.
17. **Soft delete is partly ignored.** Fetching a case or diary by ID does not filter `deletedAt`.
18. **Every case and diary belongs to one default user**, because the API payload has no user ID.

### Medium: design

19. **Dates stored as strings** (`diaryDate`, `activityDate` as `DD/MM/YY`): no correct sorting or range queries. Timestamps are UTC while activity dates are India time.
20. **Duplicate data:** two ID fields per link; `en`, `hi`, `org` identical in all 5 entries checked; `rawFirMetadata`; `pdfUrl` and `downloadUrl`; `status` and `isLocked`.
21. **`history` grows fast.** Each Day 01 consolidation stores the old text, new text and added text. A document is limited to 16 MB.
22. **Two chat systems:** `chat_histories` and `conversations` + `messages`.
23. **Mixed naming:** `userId` in some collections, `user_id` in others.
24. **N+1 queries** when computing paragraph numbers and listing diaries.
25. **`pdfPath` stores a local Windows path**, which breaks if the server moves.
26. **Missing indexes:** looking up `evidences` or `chat_histories` scans the whole collection.

## 6. How to improve

### Step 1: secure (today)
- Change the database password, remove it from `database.py` and `.env.example`, and fail at startup if `MONGODB_URI` is missing.
- Create a user with only `readWrite` on `Igwa`.
- Add token authentication to the API, take the user ID from the token, and limit CORS.
- Hash OTPs (in the service that writes them) and expire them:

```js
db.otps.createIndex({ expiresAt: 1 }, { expireAfterSeconds: 0 })
```

### Step 2: stop bad writes
Match a case on FIR number, police station, district and year. Then add unique indexes. No duplicates exist today, so they can be created now.

```js
const live = { deletedAt: { $type: "null" } }
db.cases.createIndex({ firNumber: 1, "policeStation.en": 1, "district.en": 1, firDate: 1 },
                     { unique: true, partialFilterExpression: live })
db.case_diaries.createIndex({ caseId: 1, diaryNo: 1 },   { unique: true, partialFilterExpression: live })
db.case_diaries.createIndex({ caseId: 1, diaryDate: 1 }, { unique: true, partialFilterExpression: live })
db.case_diary_entries.createIndex({ caseId: 1, paraNumber: 1 }, { unique: true, partialFilterExpression: live })
db.case_diary_entries.createIndex({ caseDiaryId: 1, entryNumber: 1 })
db.evidences.createIndex({ evidenceId: 1 }, { unique: true })
db.evidences.createIndex({ caseId: 1, uploadedAt: 1 })
db.chat_histories.createIndex({ caseId: 1, userId: 1, createdAt: 1 })
```

Notes:
- The case index uses the full FIR date. For a true "year" rule, add a `firYear` field and index that instead.
- `entryNumber` is not unique here because the code shifts the closure entry before inserting the new one.
- If NestJS manages these schemas, define the same indexes there.

Also:
- Take numbers from an atomic counter (`find_one_and_update` with `$inc`).
- Put the lock condition inside the write: `update_one({"_id": id, "isLocked": False}, ...)`.
- Use transactions when saving a diary with its entries, and when locking.

### Step 3: clean the design
- Keep one ID field per link, type ObjectId. Agree this with the NestJS team first.
- Store dates as BSON `Date`; format as `DD/MM/YY` only for display.
- Store `paraNumber` as an integer.
- Store only the languages that really differ.
- Move `history` and `auditLog` to an append-only `audit_logs` collection.
- Keep a snapshot of the data and a hash of the PDF when a diary is locked.
- Add `$jsonSchema` validators.
- Add a `police_stations` collection and reference it by ID.
- Keep evidence files in private storage with expiring links.
- Merge the two chat systems.
- Use a separate database for tests.

### Suggested target shape

```text
cases              { _id, stationId, firNumber, firYear, firDate: Date, status, assignedTo: ObjectId, ... }
case_diaries       { _id, caseId: ObjectId, diaryNo: int, diaryDate: Date, isLocked, lock: {...}, snapshotHash }
case_diary_entries { _id, caseId, diaryId: ObjectId, paraNo: int, activityAt: Date, text, evidenceIds: [ObjectId] }
evidences          { _id, evidenceId, caseId: ObjectId, storageKey, mimeType, size, sha256, uploadedBy }
audit_logs         { _id, entityType, entityId, action, userId, at: Date, before, after }
counters           { _id: "para:<caseId>", seq: int }
```
