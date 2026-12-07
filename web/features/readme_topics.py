"""使い方のトピックのページ（/readme/<トピック>）の中身（2026-12-04。画面のルール `docs/開発と試験.md` の4.4「使い方ページの型」）。

型：何をするか（intro・1行）→ 手順（steps・番号つき・1行1手順・5つまで）→ 注意（notes・枠・3つまで）。長い段落は書かない。
同じ話が別のページにあるときは、書き写さずリンクにする（links）。字数の上限は dev/tests/test_screen_rules.py が確かめる。
中身を変えたいときはここだけ（日本語 ja・英語 en の両方）。
"""

STEP_MAX, NOTE_MAX = 5, 3          # 手順・注意の数の上限
STEP_CHARS, NOTE_CHARS, INTRO_CHARS = 50, 60, 40   # 1つあたりの字数（全角換算）の上限。英語は2倍まで

# 各トピックの上に置く操作のボタン（href, tr のキー, primary か secondary）。青（primary）は先頭の1つだけ
ACTIONS = {
    "progress": [("/progress/new", "progress_upload", "primary"), ("/progress", "progress", "secondary")],
    "reports": [("/report", "report", "primary"), ("/reports", "reports", "secondary")],
    "photos": [("/photos", "home_photo_action", "primary"), ("/photos/events", "home_event_photos", "secondary")],
    "other": [],
}

# ページの下に並べる「使う画面」のリンク（href, tr のキー）。管理画面の使い方（admin/guide.py の画面の欄）と同じ形
LINKS = {
    "progress": [],
    "reports": [],
    "photos": [],
    "other": [("/annual", "home_annual_view"), ("/stats", "stats"), ("/export/html", "home_html_export"),
              ("/records", "export_record"), ("/members", "members"), ("/documents", "documents_title"),
              ("/sitemap", "sitemap")],
}

TOPICS = {
    "progress": {
        "ja": {
            "title": "進捗資料", "intro": "進捗資料は、最終版と元データを一緒に出します。",
            "steps": [
                "「進捗資料を上げる」で、自分の名前を選びます。",
                "タイトル・報告会の日付・最終版・元データを入れます。",
                "資料番号は、出てきた次の番号のままにします。",
                "元データがまだなら「元データは後で足す」にチェックします。",
                "出したあと、資料の画面で保存先とファイルを確かめます。",
            ],
            "notes": [
                "元データは、資料のフォルダの data に入ります。あとから足すときも同じ場所へ。",
                "直すときは資料の画面から。ファイルの差し替えは「直した版を上げ直す」。",
                "名前が出ないときは、メンバー表の在籍状況を確かめます。",
            ],
        },
        "en": {
            "title": "Progress materials", "intro": "Submit the final version and the source data together.",
            "steps": [
                "Choose your name from \"Upload progress materials\".",
                "Enter the title, meeting date, final file and source data.",
                "Keep the proposed next report number.",
                "If the source data is not ready, tick \"Add source data later\".",
                "After submitting, check the folder and files on the material page.",
            ],
            "notes": [
                "Source data goes into the data folder of the material. Add more there later.",
                "To fix something, use the material page. To replace the file, upload a revised version.",
                "If your name is missing, check your status in the member table.",
            ],
        },
    },
    "reports": {
        "ja": {
            "title": "業績・出張報告", "intro": "論文・発表・特許・受賞などを登録し、一覧から探せます。",
            "steps": [
                "「報告を出す」で、種類を選びます。",
                "必須の欄を入れて出します。ファイルはリンクか添付で。",
                "発表で出張したときは、同じ画面で出張も入れます。",
                "「業績の一覧」で、人・種類・年度を指定して探します。",
                "出したあとも、詳細の画面から直せます。",
            ],
            "notes": [
                "発表のない出張（聴講・打合せ）は、出張報告の一覧から出します。",
                "出張報告（Word・PDF）は帰ってから出張の画面で出します。出ていないと、週1回のTeamsに載ります。",
                "巻・号・ページが分からないときは、空欄で出せます（あとで足します）。",
            ],
        },
        "en": {
            "title": "Achievements and trips", "intro": "Register papers, talks, patents and awards, and search them in the list.",
            "steps": [
                "Choose the type from \"Submit a report\".",
                "Fill in the required fields. Add files as a link or an attachment.",
                "If you travelled for the talk, enter the trip on the same page.",
                "Search the list by person, type and fiscal year.",
                "You can fix an entry later from its detail page.",
            ],
            "notes": [
                "A trip without a talk (attending, meetings) is submitted from the trips list.",
                "Upload the trip report (Word or PDF) after you return. If missing, it appears in the weekly Teams reminder.",
                "If volume, number or pages are unknown, leave them empty and add them later.",
            ],
        },
    },
    "photos": {
        "ja": {
            "title": "活動写真", "intro": "活動写真は行事ごとに登録し、HPに載せてよいかを分けて管理します。",
            "steps": [
                "「活動写真を上げる」で、行事を選ぶか新しく作ります。",
                "HPに載せてよいかを選んで、写真を上げます。",
                "載せてよい写真と載せない写真は、2回に分けます。",
                "同じ行事に足すときは、既存の行事を選びます。",
                "「行事の写真」で、保存先と掲載可否を確かめます。",
            ],
            "notes": [
                "同じ行事の写真は、1つの行事にまとめます。",
                "掲載してよいか迷う写真は、「載せない」側にします。",
                "行事が見つからないときは、日付と行事名を確かめます。",
            ],
        },
        "en": {
            "title": "Activity photos", "intro": "Register photos by event and keep website-OK photos separate.",
            "steps": [
                "From \"Upload activity photos\", choose an event or create one.",
                "Choose whether the photos may be used on the website, then upload.",
                "Upload website-OK and not-OK photos in two separate rounds.",
                "To add to an event, choose the existing event.",
                "Check the folder and permission under \"Event photos\".",
            ],
            "notes": [
                "Keep all photos of one event under a single event.",
                "If unsure whether a photo may be published, choose \"not for the website\".",
                "If the event is not found, check the date and event name.",
            ],
        },
    },
    "other": {
        "ja": {
            "title": "その他の機能", "intro": "提出のほかに、一覧・集計・書き出しがあります。",
            "steps": [
                "{newsletter}用の一覧：年度ごとの発表・受賞・写真を見ます。",
                "集計：年度・種類・人ごとの件数を見ます。",
                "HP用HTML・記録の書き出し：担当者が使います。",
                "人のページ：その人の進捗・業績・出張をまとめて見ます。",
                "迷ったら、サイトマップから探します。",
            ],
            "notes": [
                "一覧・集計は登録済みの記録から作ります。直したら画面を開き直します。",
                "保存先が見つからないときは、画面のパスをコピーしてエクスプローラーで開きます。",
            ],
        },
        "en": {
            "title": "Other functions", "intro": "Besides submitting, there are lists, statistics and exports.",
            "steps": [
                "Annual list: view talks, awards and photos by fiscal year.",
                "Statistics: counts by year, type and person.",
                "HTML for the website and record export: used by the person in charge.",
                "Member page: progress, achievements and trips of one person.",
                "If unsure, look in the site map.",
            ],
            "notes": [
                "Lists and statistics are built from registered records. Reload after fixing.",
                "If a folder is not found, copy the path shown and open it in Explorer.",
            ],
        },
    },
}
