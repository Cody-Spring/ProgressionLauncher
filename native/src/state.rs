use crate::{
    engine::{Session, View},
    library::{Board, Row},
    scene::*,
    transfers::Progress,
};
use serde_json::Value;
use std::{
    collections::{BTreeSet, HashSet, VecDeque},
    sync::Arc,
    time::{Duration, Instant},
};
pub fn txt(v: &Value) -> &str {
    v.as_str().unwrap_or_default()
}
pub fn arr(v: &Value) -> &[Value] {
    v.as_array().map_or(&[], Vec::as_slice)
}
pub fn strings(v: &Value) -> Vec<String> {
    arr(v)
        .iter()
        .filter_map(Value::as_str)
        .map(String::from)
        .collect()
}
#[derive(Clone, Debug, Default)]
pub struct Action(pub &'static str, pub Value);
pub fn cmd(op: &'static str) -> Action {
    Action(op, Value::Null)
}
#[derive(Default)]
pub struct Page {
    pub review: Option<Box<crate::dialogs::review::Review>>,
    pub trigger: Option<Rect>,
    pub kind: &'static str,
    pub data: Value,
    pub input: String,
    pub selected: BTreeSet<String>,
    pub scroll: usize,
    pub buttons: Vec<(String, Action)>,
    pub flags: Value,
}
impl Page {
    pub fn is_menu(&self) -> bool {
        matches!(
            self.kind,
            "actions" | "importMenu" | "dropdown" | "configMenu"
        )
    }

    pub fn new(kind: &'static str, data: Value) -> Self {
        Self {
            kind,
            data,
            ..Self::default()
        }
    }
}
pub const STOCK: &str = "Ferny’s Configs";
pub const CHIPS: [(&str, Art); 11] = [
    ("Dependency issues", Art::Caution),
    ("In Progression", Art::Check),
    ("Homebrew", Art::Brew),
    ("Not in Progression", Art::Caution),
    ("Removed by homebrew", Art::Unpacked),
    ("Disabled", Art::Disabled),
    ("Missing", Art::Missing),
    ("Needs re-subscribe", Art::Repair),
    ("Game / DLC", Art::Game),
    ("Local Mods", Art::Folder),
    ("Queued", Art::Waiting),
];
pub fn symbol(r: &Row, queued: bool) -> usize {
    if queued {
        10
    } else if r.meta.source == "Game" {
        8
    } else if r.broken && !r.installed {
        7
    } else if r.excluded || r.mode == "disabled" {
        5
    } else if !r.installed && r.mode != "inactive" {
        6
    } else if r.removed_by.is_some() {
        4
    } else if r.homebrew {
        2
    } else if r.collection == "Extra" {
        3
    } else {
        1
    }
}
fn near(a: &str, b: &str) -> bool {
    let a: Vec<_> = a.chars().collect();
    let b: Vec<_> = b.chars().collect();
    if b.len() < 4 || a.len().abs_diff(b.len()) > 1 {
        return false;
    }
    let i = a.iter().zip(&b).take_while(|(a, b)| a == b).count();
    match a.len().cmp(&b.len()) {
        std::cmp::Ordering::Greater => a[i + 1..] == b[i..],
        std::cmp::Ordering::Less => a[i..] == b[i + 1..],
        _ => {
            i == a.len()
                || a[i + 1..] == b[i + 1..]
                || (i + 1 < a.len()
                    && a[i] == b[i + 1]
                    && a[i + 1] == b[i]
                    && a[i + 2..] == b[i + 2..])
        }
    }
}
pub fn group(b: &Board, s: usize) -> &[Row] {
    match s {
        0 => &b.inactive,
        1 => &b.active,
        _ => &b.missing,
    }
}
pub type Batch = (&'static str, Vec<String>);
#[derive(Default)]
pub struct State {
    pub session: Arc<Session>,
    pub board: Arc<Board>,
    pub fields: Value,
    pub ready: bool,
    pub visible: [Vec<usize>; 3],
    pub filter: [u16; 3],
    pub counts: [[usize; 11]; 3],
    pub masks: [Vec<u16>; 3],
    pub index: [Vec<String>; 3],
    pub queued: HashSet<String>,
    pub queue: VecDeque<Batch>,
    pub running: Option<Batch>,
    pub stopped: bool,
    pub progress: Option<Progress>,
    pub query: String,
    pub reversed: bool,
    pub fuzzy: bool,
    pub offset: [i32; 5],
    pub details: bool,
    pub configs: bool,
    pub configs_front: bool,
    pub activity: bool,
    pub logs: Vec<String>,
    pub primary: String,
    pub anchor: String,
    pub selected: BTreeSet<String>,
    pub reveal: bool,
    pub hover: Hit,
    pub press: Hit,
    pub pos: (i32, i32),
    pub down: (i32, i32),
    pub dragging: bool,
    pub last: Option<(String, Instant)>,
    pub hover_since: Option<Instant>,
    pub tooltip: bool,
    pub status: (String, Art, u32),
    pub notice: Option<(String, Instant)>,
    pub busy: &'static str,
    pub message: String,
    pub closing: bool,
    pub pages: Vec<Page>,
    pub focus: Option<bool>,
    pub cursor: Option<usize>,
    pub packs: Value,
    pub comparison: Value,
    pub draft: Value,
    pub upgrade: Value,
    pub checking: bool,
    pub current: bool,
    pub artwork: Option<(u64, u32, u32)>,
    pub scan: u64,
    pub last_watch: Option<Instant>,
    pub watching: bool,
    pub waiting_probe: bool,
    pub work: Vec<(Action, Action)>,
    pub paused: VecDeque<(Action, Action)>,
}
impl Default for Art {
    fn default() -> Self {
        Self::Refresh
    }
}
impl State {
    pub fn opt(&self, k: &str) -> bool {
        self.fields["options"][k] == true
    }
    pub fn row_height(&self) -> i32 {
        if self.opt("spacious") {
            42
        } else {
            30
        }
    }
    pub fn message(&self) -> Option<&str> {
        if !self.message.is_empty() {
            Some(&self.message)
        } else {
            self.notice.as_ref().map(|x| x.0.as_str())
        }
    }
    pub fn notify(&mut self, m: impl Into<String>) {
        self.notice = Some((m.into(), Instant::now() + Duration::from_secs(4)))
    }
    pub fn page(&self) -> &Page {
        self.pages.last().unwrap()
    }
    pub fn page_mut(&mut self) -> &mut Page {
        self.pages.last_mut().unwrap()
    }
    pub fn modal(&self) -> &'static str {
        self.pages.last().map_or("", |p| p.kind)
    }
    pub fn push(&mut self, p: Page) {
        self.focus = Some(matches!(p.kind, "name" | "saves" | "review" | "custom"));
        self.cursor = None;
        self.hover = Hit::None;
        self.pages.push(p)
    }
    pub fn pop(&mut self) {
        self.pages.pop();
        self.hover = Hit::None;
        self.cursor = None;
        self.focus = Some(false)
    }
    pub fn input(&self) -> &str {
        self.pages.last().map_or(&self.query, |p| &p.input)
    }
    pub fn row(&self, s: usize, i: usize) -> &Row {
        &group(&self.board, s)[i]
    }
    pub fn position(&self) -> Option<(usize, usize)> {
        (0..3).find_map(|s| {
            group(&self.board, s)
                .iter()
                .position(|r| r.meta.id == self.primary)
                .map(|i| (s, i))
        })
    }
    pub fn picked(&self) -> impl Iterator<Item = &Row> {
        self.board
            .iter()
            .filter(|r| r.meta.source != "Game" && self.selected.contains(&r.meta.id))
    }
    pub fn select(&mut self, s: usize, i: usize, c: bool, shift: bool, auto: bool) {
        let id = self.row(s, i).meta.id.clone();
        let c = c
            && self.visible[s]
                .iter()
                .any(|&j| self.row(s, j).meta.id == self.primary);
        if shift {
            if let (Some(a), Some(b)) = (
                self.visible[s]
                    .iter()
                    .position(|&j| self.row(s, j).meta.id == self.anchor),
                self.visible[s].iter().position(|&j| j == i),
            ) {
                let range = self.visible[s][a.min(b)..=a.max(b)]
                    .iter()
                    .map(|&j| self.row(s, j).meta.id.clone())
                    .collect::<Vec<_>>();
                if !c {
                    self.selected.clear()
                }
                self.selected.extend(range);
            } else {
                self.selected = BTreeSet::from([id.clone()]);
                self.anchor = id.clone()
            }
        } else {
            if !c {
                self.selected.clear()
            }
            if !self.selected.insert(id.clone()) {
                self.selected.remove(&id);
                self.primary = self.selected.last().cloned().unwrap_or_default();
                self.anchor = self.primary.clone();
                return;
            }
            self.anchor = id.clone();
        }
        if id != self.primary {
            self.offset[3] = 0
        }
        self.primary = id;
        if auto && self.fields["options"]["panel"] == "auto" {
            self.details = true;
            self.configs_front = false
        }
    }
    pub fn search(&mut self, q: String) {
        if !self.pages.is_empty() {
            let p = self.page_mut();
            p.input = q;
            if let Some(review) = &mut p.review {
                review.filter(&p.input);
            }
            p.scroll = 0;
            self.cursor = None;
            return;
        }
        self.query = q;
        self.offset[..3].fill(0);
        self.reindex();
        let old = self
            .position()
            .filter(|&(s, i)| self.visible[s].contains(&i));
        if let Some((s, i)) = old.or_else(|| {
            [1, 2, 0]
                .into_iter()
                .find_map(|s| self.visible[s].first().map(|&i| (s, i)))
        }) {
            self.select(s, i, false, false, false)
        } else {
            self.selected.clear();
            self.primary.clear();
            self.anchor.clear()
        }
    }
    pub fn clear(&mut self) {
        self.filter = [0; 3];
        self.query.clear();
        self.offset[..3].fill(0);
        self.reindex();
        self.reveal = true
    }
    pub fn populate(&mut self, v: View, op: &str) {
        let first = !self.ready;
        self.ready = true;
        self.fields = v.fields;
        if first {
            self.details = self.fields["options"]["panel"] == "open";
            self.activity = self.opt("activity");
            self.configs = self.opt("configs_side") && self.opt("configs_open");
        }
        if !matches!(op, "change" | "settings" | "apply" | "home") {
            self.scan += 1;
        }
        self.board = v.board;
        self.index = std::array::from_fn(|s| {
            group(&self.board, s)
                .iter()
                .map(|r| format!("{} {} {}", r.meta.name, r.meta.package, r.meta.id).to_lowercase())
                .collect()
        });
        if self.selected.len() > 8 {
            let current: HashSet<_> = self.board.iter().map(|m| m.meta.id.as_str()).collect();
            self.selected.retain(|id| current.contains(id.as_str()));
        } else {
            self.selected.retain(|id| self.board.find(id).is_ok());
        }
        if self.position().is_none() {
            if let Some(r) = self
                .board
                .active
                .iter()
                .find(|r| r.meta.source != "Game")
                .or_else(|| self.board.iter().next())
            {
                self.primary = r.meta.id.clone();
                self.anchor = self.primary.clone();
                self.selected = BTreeSet::from([self.primary.clone()]);
            }
        }
        self.reindex();
        let belongs = |r: &&Row| r.meta.source != "Game" && (r.homebrew || r.collection != "Extra");
        let missing = self
            .board
            .missing
            .iter()
            .filter(belongs)
            .filter(|r| r.required)
            .count();
        let off = self
            .board
            .inactive
            .iter()
            .filter(belongs)
            .filter(|r| !r.excluded)
            .count();
        let extra = self
            .board
            .active
            .iter()
            .filter(|r| r.meta.source != "Game" && !belongs(r))
            .count();
        let enabled = arr(&self.fields["home"])
            .iter()
            .filter(|p| p["enabled"] == true)
            .collect::<Vec<_>>();
        let replacements = enabled
            .iter()
            .filter(|p| p["mode"] == "replace")
            .collect::<Vec<_>>();
        let name = match replacements.len() {
            0 if enabled.is_empty() => "Progression pack",
            0 => "Progression + homebrew",
            1 => txt(&replacements[0]["title"]),
            _ => "Your homebrew packs",
        };
        let mods = |n| if n == 1 { "mod" } else { "mods" };
        let suffix = if extra == 0 {
            String::new()
        } else {
            format!(", plus {extra} additional active")
        };
        self.status = if !txt(&self.fields["error"]).is_empty() {
            (
                "Could not load the mod library".into(),
                Art::Caution,
                0xffbc71,
            )
        } else if missing > 0 {
            (
                format!("{missing} {} from {name} missing{suffix}", mods(missing)),
                Art::Download,
                0xffc875,
            )
        } else if off > 0 {
            (
                format!("{off} {} from {name} inactive{suffix}", mods(off)),
                Art::Change,
                0x87d5df,
            )
        } else if extra > 0 {
            (
                format!("{name} fully installed{suffix}"),
                Art::Extras,
                0x87d5df,
            )
        } else {
            (format!("{name} fully installed!"), Art::Check, 0x66e85f)
        };
        if self.activity && op != "activity" {
            self.background("activity")
        }
    }
    pub fn reindex(&mut self) {
        self.queued = strings(&self.fields["removing"])
            .into_iter()
            .chain(
                self.queue
                    .iter()
                    .chain(&self.running)
                    .flat_map(|(_, ids)| ids.iter().cloned()),
            )
            .collect();
        let unloaded = self
            .board
            .missing
            .iter()
            .chain(&self.board.inactive)
            .filter(|r| r.homebrew || r.collection != "Extra")
            .count();
        let query = self.query.to_lowercase();
        let terms: Vec<_> = query.split_whitespace().collect();
        self.fuzzy = !terms.is_empty()
            && !self
                .index
                .iter()
                .flatten()
                .any(|text| terms.iter().all(|t| text.contains(t)));
        for s in 0..3 {
            let mask = self.filter[s];
            let axes = 1 | 1 << 9;
            self.counts[s] = [0; 11];
            self.visible[s].clear();
            self.masks[s].clear();
            for (i, r) in group(&self.board, s).iter().enumerate() {
                let mut flags = 1 << symbol(r, self.queued.contains(&r.meta.id));
                if r.local || r.meta.source == "Local" || r.alternate {
                    flags |= 1 << 9
                }
                if s == 1
                    && (unloaded > 100 || (!r.homebrew && r.collection == "Extra"))
                    && r.issue.iter().any(|i| i.starts_with("Requires "))
                {
                    flags |= 1
                }
                self.masks[s].push(flags);
                let text = &self.index[s][i];
                if !terms.iter().all(|t| {
                    text.contains(t)
                        || self.fuzzy
                            && text
                                .split(|c: char| !c.is_alphanumeric())
                                .any(|word| near(word, t))
                }) {
                    continue;
                }
                for k in 0..11 {
                    if flags & (1 << k) != 0 {
                        self.counts[s][k] += 1
                    }
                }
                if mask & axes & flags == mask & axes
                    && (mask & !axes == 0 || mask & !axes & flags != 0)
                {
                    self.visible[s].push(i)
                }
            }
            if s != 1 && self.reversed {
                self.visible[s].reverse()
            }
        }
    }
}
