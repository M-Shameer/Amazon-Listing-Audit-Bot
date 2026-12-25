# Architecture and diagrams

How the Amazon Listing Audit Bot is put together. The diagrams are Mermaid, so GitHub draws
them and they stay editable as text. The short flow is in the README under "How it works";
this page goes deeper.

## 1. Layered architecture

```mermaid
flowchart TB
    subgraph UI["Presentation: Streamlit (app.py, ui/)"]
        U1[Audit + results pages]
        U2[Spec, content, image text pages]
        U3[Stock & Buy Box, Saved Listings]
    end

    subgraph SV["Business logic (services/)"]
        S1[audit_service<br/>batch_audit_service]
        S2[audit_engine]
        S3[spec_service<br/>consistency_checker<br/>family_checks]
        S4[stock_check_service<br/>variation_service]
        S5[history_service<br/>issue_report]
    end

    subgraph MD["Browser + checks (modules/)"]
        M1[amazon_uk_session<br/>Playwright Chromium,<br/>saved UK postcode]
        M2[amazon_extractor<br/>listing_content]
        M3[buybox_audit, quality_rules,<br/>spec_checker, size_text,<br/>design_match, visual_check]
        M4[image_text<br/>offline OCR]
    end

    subgraph ST["Storage + output"]
        DB[(SQLite<br/>database/)]
        XL[[Excel reports<br/>reports/]]
        CF[(config/<br/>settings)]
    end

    AMZ[Amazon UK product pages]

    UI --> SV
    S1 --> S2 --> MD
    S3 --> M3
    S4 --> M1
    M1 --> AMZ
    M1 --> M2 --> M3
    M2 --> M4
    S5 --> DB
    S5 --> XL
    UI --> CF
```

The UI only displays results. Browser work lives in `modules/`, business logic in `services/`,
reports in `reports/` and storage in `database/`.

## 2. One audit run (sequence)

```mermaid
sequenceDiagram
    actor User
    participant UI as Streamlit UI
    participant AS as audit_service
    participant PW as Playwright session
    participant CH as Checks (modules)
    participant OCR as Offline OCR
    participant DB as SQLite history

    User->>UI: Paste ASINs or links, press Run Audit
    UI->>AS: start batch
    loop each product
        AS->>PW: open page with saved UK postcode
        PW-->>AS: Buy Box, listing, product info,<br/>A+, images, videos
        AS->>CH: quality, spelling, spec,<br/>size text, design, colour
        AS->>OCR: text inside images (background)
        CH-->>AS: issues with severity
        OCR-->>AS: image text issues
    end
    AS->>DB: save run + findings
    AS-->>UI: one row per product
    UI-->>User: results, filters, Excel report
```

## 3. Life of a finding

```mermaid
stateDiagram-v2
    [*] --> NotStarted: found in an audit
    NotStarted --> InProgress
    InProgress --> CorrectedBySeller
    CorrectedBySeller --> WaitingForRecheck
    WaitingForRecheck --> VerifiedFixed: recheck no longer finds it
    WaitingForRecheck --> StillPresent: recheck still finds it
    StillPresent --> InProgress
    VerifiedFixed --> [*]
```

The statuses match the Correction Tracker: Not Started, In Progress, Corrected by Seller,
Waiting for Recheck, Verified Fixed, Still Present.

## 4. Install and update flow (Windows)

```mermaid
flowchart LR
    subgraph Main["Main laptop"]
        DEV[Code changes] --> PUB["Publish Update.bat"]
    end
    PUB --> GH[(GitHub repo)]
    subgraph Team["Any other laptop"]
        INS["Install Audit Bot.bat<br/>one time: private .venv + desktop icon"] --> RUN["Start Audit Bot.bat<br/>opens the dashboard"]
        UPD["Update Audit Bot.bat<br/>pulls the latest version"] --> RUN
    end
    GH --> UPD
```

No terminal commands for the person using it: install once, start from the desktop icon,
update with one click.
