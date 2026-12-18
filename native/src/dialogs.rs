mod configs;
mod preferences;
pub(crate) mod review;
mod widgets;
use crate::{
    commands::{delta, mode, preset, transfer},
    platform::valid_id,
    scene::*,
    state::*,
};
pub(crate) use configs::has_preset_menu;
use serde_json::{json, Value};
const GOLD: u32 = 0xf3bd71;
const DIM: u32 = 0xc5ccd4;
const FG: u32 = 0xe8edf3;
const ICE: u32 = 0x8ed4ce;
pub(crate) const SAVE_PRESET: &str = "Save current configs as preset";
const SAVE_PRESET_WIDTH: i32 = 256;
const TABS: [&str; 4] = ["General", "File locations", "Homebrew packs", "Advanced"];
type Button = (String, Action);
type Buttons = Vec<Button>;
fn btn(name: impl Into<String>, a: Action) -> Button {
    (name.into(), a)
}
fn open(action: &str, id: &str) -> Action {
    Action("open", json!({"action":action,"id":id}))
}
fn flag(k: &str) -> Action {
    Action("flag", json!(k))
}
fn select(id: &str) -> Action {
    Action("select", json!(id))
}
fn option(k: &str, v: Value) -> Action {
    Action("option", json!([k, v]))
}
fn shown_value(v: &Value) -> String {
    v.as_str().map_or_else(
        || {
            if v.is_null() {
                "—".into()
            } else {
                v.to_string()
            }
        },
        String::from,
    )
}
#[derive(Default)]
struct Line {
    text: String,
    color: u32,
    buttons: Buttons,
    toggle: Option<(bool, Action)>,
}
#[derive(Default)]
struct Sheet {
    title: String,
    rows: Vec<Line>,
    bottom: Buttons,
    input: &'static str,
}
impl Sheet {
    fn line(&mut self, t: impl Into<String>, color: u32, buttons: Buttons) {
        self.rows.push(Line {
            text: t.into(),
            color,
            buttons,
            ..Line::default()
        })
    }
    fn note(&mut self, t: impl AsRef<str>, color: u32) {
        for s in wrap(t.as_ref(), 630) {
            self.line(s, color, vec![])
        }
    }
    fn buttons(&mut self, buttons: Buttons) {
        self.line("", FG, buttons)
    }
    fn check(&mut self, t: impl Into<String>, on: bool, a: Action) {
        self.rows.push(Line {
            text: t.into(),
            color: FG,
            toggle: Some((on, a)),
            ..Line::default()
        })
    }
    fn create(l: &State, p: &Page) -> Self {
        let d = &p.data;
        let mut b = Sheet {
            title: match p.kind {
                "confirm" => txt(&d["title"]),
                "migration" => "Python version detected",

                "updates" => "Collection changes",
                "applied" => "Homebrew changes applied",
                "local" => "Local mod updates",
                "actions" => "Mod actions",
                "saves" => "Import list from save",
                "importMenu" => "Import list",
                "import" => "Review imported list",
                "jobs" => "Downloads and activity",
                "failed" => "Incomplete downloads",
                "upgrade" => "Launcher update",
                "startup" => "Couldn’t load your mod lists",
                "activity" => "Activity",
                "filters" => "Filter mods",
                "custom" => "Save as a personal preset",
                "name" => match txt(&d["op"]) {
                    "rename" => "Rename preset",
                    "duplicate" => "Duplicate preset",
                    _ => SAVE_PRESET,
                },
                _ => "Progression Launcher",
            }
            .into(),
            ..Self::default()
        };
        match p.kind {
            "dropdown" => {
                let (title, values) = match txt(&d["key"]) {
                    "panel" => (
                        "Mod details",
                        vec![
                            ("auto", "Open on selection"),
                            ("open", "Open on startup"),
                            ("closed", "Keep closed"),
                        ],
                    ),
                    "side" => ("Details side", vec![("right", "Right"), ("left", "Left")]),
                    _ => (
                        "Homebrew packs",
                        vec![
                            ("add", "Add to Progression"),
                            ("replace", "Replace Progression"),
                            ("remove", "Remove from Progression"),
                        ],
                    ),
                };
                b.title = title.into();
                for (k, label) in values {
                    b.buttons(vec![btn(label, Action("chooseValue", json!(k)))])
                }
            }
            "confirm" => {
                b.note(txt(&d["message"]), FG);
                if p.flags["remember"].is_boolean() {
                    b.check(
                        "Don’t ask again",
                        p.flags["remember"] == true,
                        flag("remember"),
                    )
                }
                b.bottom = p
                    .buttons
                    .iter()
                    .enumerate()
                    .map(|(i, (label, _))| btn(label, Action("answer", json!(i))))
                    .collect();
                b.bottom.push(btn(
                    if p.buttons.is_empty() {
                        "Close"
                    } else {
                        "Cancel"
                    },
                    cmd("dismiss"),
                ))
            }
            "startup" => {
                b.note(txt(d), GOLD);
                b.bottom.push(btn("Retry", cmd("retry")))
            }
            "migration" => {
                b.note("Select what to import from your previous launcher. The original files stay in place.",DIM);
                for k in strings(d) {
                    b.check(
                        match k.as_str() {
                            "cache" => "Progression collection cache",
                            "home" => "Homebrew packs",
                            "sources" => "Mod source choices",
                            "presets" => "Config presets",
                            "pins" => "Pinned mods",
                            "disabled" => "Disabled mods",
                            "moves" => "Temporary list moves",
                            _ => "Settings and file locations",
                        },
                        p.selected.contains(&k),
                        select(&k),
                    )
                }
                b.bottom = vec![
                    btn("Skip import", cmd("skip")),
                    btn("Import selected", cmd("migrate")),
                ]
            }

            "name" | "custom" => {
                b.input = "Preset name";
                if p.kind == "custom" {
                    b.note(
                        "Name your personal mix. Ferny’s preset stays unchanged.",
                        DIM,
                    );
                }
                b.bottom.push(btn(
                    &b.title,
                    cmd(if p.kind == "name" {
                        "submitName"
                    } else {
                        "custom"
                    }),
                ))
            }
            "actions" => {
                if let Some((s, i)) = l.position() {
                    let m = l.row(s, i);
                    let picked = l.picked().map(|r| r.meta.id.clone()).collect::<Vec<_>>();
                    let workshop = picked
                        .iter()
                        .filter(|id| valid_id(id))
                        .cloned()
                        .collect::<Vec<_>>();
                    let mut items = vec![];
                    if m.installed && !m.excluded {
                        let ids = l
                            .picked()
                            .filter(|r| r.installed && !r.excluded)
                            .map(|r| r.meta.id.clone())
                            .collect::<Vec<_>>();
                        items.push(btn(
                            if s == 1 { "Deactivate" } else { "Activate" },
                            mode(if s == 1 { "inactive" } else { "active" }, &ids),
                        ))
                    }
                    for (k, title) in [
                        ("pinned", "Pin to always include"),
                        ("disabled", "Disable after reset"),
                        ("default", "Use pack default"),
                    ] {
                        items.push(btn(title, mode(k, &picked)))
                    }
                    if !workshop.is_empty() {
                        for (k, title) in [
                            ("subscribe", "Subscribe on Steam"),
                            ("download", "Download local copy"),
                            ("repair", "Re-subscribe on Steam"),
                            ("unsubscribe", "Unsubscribe and delete"),
                            ("cancel", "Remove from queue"),
                        ] {
                            if k != "cancel" || !l.queue.is_empty() {
                                items.push(btn(title, transfer(k, &workshop)))
                            }
                        }
                    }
                    if l.picked().any(|r| r.installed && r.meta.source == "Local") {
                        items.push(btn("Remove local copy", cmd("removeLocal")))
                    }
                    if m.installed {
                        items.push(btn("Open mod folder", open("folder", &m.meta.id)))
                    }
                    if valid_id(&m.meta.id) {
                        items.push(btn("View on Workshop", open("workshop", &m.meta.id)))
                    }
                    for item in items {
                        b.buttons(vec![item])
                    }
                }
            }
            "filters" => {
                let s = d.as_u64().unwrap() as usize;
                for (k, (title, _)) in CHIPS.iter().enumerate() {
                    if l.counts[s][k] > 0 || l.filter[s] & (1 << k) != 0 {
                        b.check(
                            format!("{title}   {}", l.counts[s][k]),
                            l.filter[s] & (1 << k) != 0,
                            Action("filter", json!([s, 1 << k])),
                        )
                    }
                }
            }
            "activity" => {
                for msg in &l.logs {
                    b.note(msg, DIM)
                }
            }
            "updates" | "applied" => {
                b.note(
                    format!(
                        "{}   ·   {}",
                        delta(d),
                        if p.kind == "updates" {
                            "Apply list only keeps all installed copies."
                        } else {
                            "Choose which files to install or remove."
                        }
                    ),
                    DIM,
                );
                for group in ["added", "removed"] {
                    for m in arr(&d[group]) {
                        let id = txt(&m["item_id"]);
                        let mut actions = vec![];
                        let added = group == "added";
                        let mut text = format!(
                            "{}   {}   ·   {}",
                            if added { "+" } else { "−" },
                            if txt(&m["title"]).is_empty() {
                                id
                            } else {
                                txt(&m["title"])
                            },
                            txt(&m["collection"])
                        );
                        if added {
                            if l.board.find(id).is_ok_and(|r| r.installed) {
                                text.push_str("   ·   Installed")
                            } else {
                                actions.push(btn("Subscribe", transfer("subscribe", &[id.into()])));
                                actions
                                    .push(btn("Download local", transfer("download", &[id.into()])))
                            }
                        } else if l.removable(id) {
                            actions.push(btn(
                                "Unsubscribe and delete",
                                transfer("unsubscribe", &[id.into()]),
                            ))
                        }
                        b.line(text, if added { ICE } else { GOLD }, actions)
                    }
                }
                if p.kind == "updates" {
                    b.bottom = vec![
                        btn("Apply list only", cmd("apply")),
                        btn("Apply all changes", cmd("applyAll")),
                        btn("Later", cmd("dismiss")),
                    ]
                }
            }
            "local" => {
                b.note(format!("{} local copies have newer or unverified versions. Steam maintains subscribed copies separately.",arr(d).len()),DIM);
                for id in strings(d) {
                    b.check(
                        l.board.find(&id).map_or(&id, |m| &m.meta.name),
                        p.selected.contains(&id),
                        select(&id),
                    )
                }
                if !p.selected.is_empty() {
                    b.bottom.push(btn(
                        format!("Update selected ({})", p.selected.len()),
                        cmd("downloadSelected"),
                    ))
                }
            }
            "importMenu" => {
                b.buttons(vec![btn("From a saved game…", cmd("readSaves"))]);
                b.buttons(vec![btn(
                    "From an exported list…",
                    Action("import", json!({"exportFile":true})),
                )])
            }
            "saves" => {
                b.input = "Find a saved game";
                for file in arr(d).iter().filter(|f| {
                    txt(&f["name"])
                        .to_lowercase()
                        .contains(&p.input.to_lowercase())
                }) {
                    let info = &file["info"];
                    let name = txt(&file["name"]);
                    let date = chrono::DateTime::from_timestamp(
                        file["modified"].as_i64().unwrap_or_default(),
                        0,
                    )
                    .map(|d| {
                        d.with_timezone(&chrono::Local)
                            .format("%Y-%m-%d %H:%M")
                            .to_string()
                    })
                    .unwrap_or_default();
                    if info["error"].is_string() {
                        b.note(format!("{name}   ·   {}", txt(&info["error"])), GOLD)
                    } else {
                        b.buttons(vec![btn(
                            format!("{name}    ·    {date}    ·    {} changes", info["count"]),
                            Action("import", json!({"name":name})),
                        )])
                    }
                }
                if b.rows.is_empty() {
                    b.note("No matching saves. Browse for a RimWorld save.", DIM)
                }
                b.bottom.push(btn(
                    "Browse for save…",
                    Action("import", json!({"name":""})),
                ))
            }
            "import" => {
                b.note(
                    format!(
                        "Game version {}   ·   Current {}   ·   {} changes",
                        txt(&d["version"]),
                        l.board.version,
                        arr(&d["changes"]).len()
                    ),
                    DIM,
                );
                b.check(
                    "Keep my pins and disables",
                    p.flags["preserve"] == true,
                    flag("preserve"),
                );
                if !arr(&d["absent"]).is_empty() {
                    b.check(
                        "Subscribe to missing Workshop mods",
                        p.flags["subscribe"] == true,
                        flag("subscribe"),
                    )
                }
                for msg in strings(&d["dlc"]) {
                    b.note(msg, GOLD)
                }
                for c in arr(&d["changes"]) {
                    let id = txt(&c["id"]);
                    let label = format!(
                        "{}   ·   {}{}",
                        if c["on"] == true {
                            "Activate"
                        } else {
                            "Deactivate"
                        },
                        txt(&c["name"]),
                        if c["locked"] == true {
                            "   ·   override"
                        } else {
                            ""
                        }
                    );
                    if c["locked"] == true && p.flags["preserve"] == true {
                        b.note(label, DIM)
                    } else {
                        b.check(label, p.selected.contains(id), select(id))
                    }
                }
                for item in arr(&d["absent"]) {
                    b.note(format!("Missing   ·   {}", txt(&item["name"])), GOLD)
                }
                for key in ["unknown", "skipped"] {
                    for item in strings(&d[key]) {
                        b.note(format!("{key}   ·   {item}"), DIM)
                    }
                }
                b.bottom
                    .push(btn("Import selected changes", cmd("applyImport")))
            }
            "jobs" => {
                b.note(
                    l.message().unwrap_or(if l.queue.is_empty() {
                        "No active tasks"
                    } else {
                        "Queue paused"
                    }),
                    ICE,
                );
                if l.running.is_some() || l.busy == "install" {
                    b.bottom.push(btn("Stop downloads", cmd("stop")))
                } else if !l.queue.is_empty() {
                    b.bottom.push(btn("Resume queue", cmd("drain")))
                }
                for (i, (op, ids)) in l.queue.iter().enumerate() {
                    let mut buttons =
                        vec![btn("Remove from queue", Action("cancelQueue", json!(i)))];
                    if i > 0 {
                        buttons.push(btn("Move up", Action("reorder", json!(i))))
                    }
                    b.line(format!("{op}   ·   {} mods", ids.len()), FG, buttons)
                }
                if let Some(pr) = &l.progress {
                    for id in &pr.active {
                        b.line(
                            format!(
                                "{}    {}",
                                l.board.find(id).map_or(id, |m| &m.meta.name),
                                pr.percent
                                    .get(id)
                                    .map_or(String::new(), |n| format!("{n}%"))
                            ),
                            DIM,
                            vec![],
                        )
                    }
                }
            }
            "failed" => {
                b.note("These items are incomplete or unavailable. Steam may still be downloading. Skipping moves them to inactive until reset.",GOLD);
                for id in strings(d) {
                    b.note(l.board.find(&id).map_or(&id, |m| &m.meta.name), FG)
                }
                b.bottom = vec![
                    btn("Retry locally", cmd("retryLocal")),
                    btn("Skip listed mods and continue", cmd("skipFailed")),
                    btn("Cancel setup", cmd("dismiss")),
                ]
            }
            "upgrade" => {
                b.note(format!("Progression Launcher {} is available. The launcher verifies the published checksum and backs up this executable before replacement.",txt(&d["tag"])),FG);
                if d["checksummed"] == true {
                    b.bottom.push(btn("Install update", cmd("installUpgrade")))
                }
                b.bottom.push(btn("Open releases", open("releases", "")))
            }
            _ => (),
        }
        b
    }
}

impl Scene {
    fn controls(&mut self, l: &State, r: Rect, buttons: &[Button], stretch: bool) -> i32 {
        let mut right = r.0 + r.2;
        let total = buttons
            .iter()
            .map(|(s, _)| s.chars().count() as i32 * 8 + 34)
            .sum::<i32>()
            .max(1);
        for (label, action) in buttons.iter().rev() {
            let ideal = label.chars().count() as i32 * 8 + 34;
            let width = if stretch || total > r.2 {
                ideal * r.2 / total
            } else {
                ideal
            };
            right -= width;
            let rect = Rect(right + 3, r.1 + 1, width - 6, r.3 - 3);
            let hit = self.action(action.clone());
            self.button(l, rect, hit, label, 14);
            self.choices.push((rect, hit));
        }
        right - r.0
    }
    pub fn dialog(&mut self, l: &mut State) {
        let w = self.layout.w;
        let h = self.layout.h;
        let p = l.page();
        self.layout.input = Rect(-120, -120, 0, 0);
        if p.is_menu() {
            if let Some(parent) = l.pages.iter().rev().nth(1) {
                match parent.kind {
                    "settings" => self.preferences(l, parent),
                    "configs" => self.manager(l, parent),
                    _ => {}
                }
                let r = self.layout.input;
                if r.2 > 0 {
                    self.block(r, 0x282b32, 0x545961, 3);
                    let val = if parent.input.is_empty() {
                        "Steam collection link or ID"
                    } else {
                        &parent.input
                    };
                    self.text(Rect(r.0 + 8, r.1, r.2 - 16, r.3), val, 14, DIM);
                    self.layout.input = Rect(-120, -120, 0, 0);
                }
            }
            let items = if p.kind == "configMenu" {
                configs::preset_actions(l, txt(&p.data))
            } else {
                Sheet::create(l, p)
                    .rows
                    .into_iter()
                    .flat_map(|row| row.buttons)
                    .collect()
            };
            self.popup(l, p, items);
            return;
        }
        self.hits.clear();
        match p.kind {
            "settings" => self.preferences(l, p),
            "configs" => self.manager(l, p),
            "review" => self.review(l, p),
            _ => self.sheet(l, p, w, h),
        }
        if let Some((r, _)) = l.cursor.and_then(|i| self.choices.get(i)) {
            self.flat(Rect(r.0, r.1 + r.3 - 2, r.2, 2), ICE)
        }
        if let Some(review) = &mut l.page_mut().review {
            for i in 0..2 {
                review.scroll[i] =
                    review.scroll[i].min((self.layout.max[i] / review::ROW) as usize);
            }
        } else if l.page().scroll > self.max_page {
            l.page_mut().scroll = self.max_page
        }
    }
    fn sheet(&mut self, l: &State, p: &Page, w: i32, h: i32) {
        let sheet = Sheet::create(l, p);
        let dw = if matches!(p.kind, "name" | "custom") {
            472
        } else {
            790.min(w - 48)
        };
        let rh = 36;
        let top = 58 + if sheet.input.is_empty() { 0 } else { 42 };
        let foot = 56;
        let dh = (top + foot + sheet.rows.len() as i32 * rh + 8).min(h * 94 / 100);
        let (x, y) = ((w - dw) / 2, (h - dh) / 2);
        let left = x + 22;
        let width = dw - 44;
        self.flat(Rect(0, 0, w, h), 0x99030910);
        self.block(Rect(x, y, dw, dh), 0x151e2a, 0x566575, 5);
        self.flat(Rect(x + 1, y + 1, dw - 2, 45), 0x202b39);
        self.label(
            Rect(left, y + 1, width - 38, 45),
            sheet.title,
            18,
            FG,
            700,
            false,
        );
        if !matches!(p.kind, "startup" | "migration") {
            let r = Rect(x + dw - 46, y + 6, 34, 34);
            if l.hover == Hit::Cmd("dismiss") {
                self.flat(r, 0x793837)
            }
            self.label(r, "×", 22, FG, 400, true);
            self.hits.push((r, Hit::Cmd("dismiss")));
            self.choices.push((r, Hit::Cmd("dismiss")))
        }
        if !sheet.input.is_empty() {
            self.text(Rect(left, y + top - 42, 142, 31), sheet.input, 14, DIM);
            self.layout.input = Rect(left + 146, y + top - 42, width - 146, 31)
        }
        let rows = ((dh - top - foot) / rh).max(1) as usize;
        let scroll = self.page_bar(
            p,
            Rect(x + dw - 18, y + top, 14, rows as i32 * rh),
            sheet.rows.len(),
            rows,
        );
        let rw = width - if self.max_page > 0 { 13 } else { 0 };
        for (i, line) in sheet.rows.iter().skip(scroll).take(rows).enumerate() {
            let ty = y + top + i as i32 * rh;
            let remaining = self.controls(
                l,
                Rect(left, ty, rw, rh),
                &line.buttons,
                line.text.is_empty(),
            );
            if let Some((on, a)) = &line.toggle {
                self.tick_box(l, Rect(left, ty, remaining, rh), &line.text, *on, a.clone());
            } else if !line.text.is_empty() {
                self.label(
                    Rect(left, ty, remaining - 5, rh),
                    &line.text,
                    14,
                    line.color,
                    400,
                    false,
                )
            }
        }
        self.flat(Rect(x + 1, y + dh - foot, dw - 2, foot - 1), 0x192635);
        let remaining = self.controls(l, Rect(left, y + dh - 46, width, 36), &sheet.bottom, false);
        self.text(
            Rect(left, y + dh - 46, remaining - 5, 36),
            &l.message,
            13,
            DIM,
        )
    }
}
