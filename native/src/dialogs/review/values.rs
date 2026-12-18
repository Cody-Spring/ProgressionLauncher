use super::{txt, Value};
use indexmap::IndexMap;

pub(super) struct Field {
    pub key: String,
    pub mine: String,
    pub ferny: String,
    pub old: String,
}

impl Field {
    pub fn matches(&self, needle: &str) -> bool {
        let name = self.key.to_lowercase();
        name.contains(needle) || name.replace(' ', "").contains(needle)
    }
}

fn setting(path: &str) -> String {
    let mut name = String::new();
    for part in path.split(" / ") {
        if matches!(
            part,
            "" | "SettingsBlock" | "ModSettings" | "#" | "$pairs" | "$items" | "$list"
        ) {
            continue;
        }
        if !name.is_empty() {
            name.push_str(" › ");
        }
        let mut lower = false;
        for ch in part.trim_start_matches('@').chars() {
            if lower && ch.is_uppercase() {
                name.push(' ');
            }
            name.push(ch);
            lower = ch.is_lowercase();
        }
    }
    if name.is_empty() {
        "Value".into()
    } else {
        name
    }
}

fn display(value: Option<&str>) -> String {
    match value {
        Some("") => "(empty)".into(),
        None => "Not set".into(),
        Some(s) => s.into(),
    }
}

// XML leaves use "#" for text. A whole branch can arrive as one choice when
// one preset stores children and the other has an empty element.
type Leaves = IndexMap<String, [Option<String>; 3]>;

fn collect(node: &Value, path: &str, side: usize, leaves: &mut Leaves) -> Option<()> {
    match node {
        Value::Object(map) => {
            for (key, child) in map {
                match key.as_str() {
                    "#" | "$list" | "$pairs" | "$items" => collect(child, path, side, leaves)?,
                    _ => collect(child, &format!("{path} / {key}"), side, leaves)?,
                }
            }
        }
        Value::Array(items) => {
            for (i, item) in items.iter().enumerate() {
                let tag = item[0].as_str()?;
                let name = if tag == "li" { "Item" } else { tag };
                collect(
                    &item[1],
                    &format!("{path} / {name} {}", i + 1),
                    side,
                    leaves,
                )?;
            }
        }
        Value::String(s) => leaves.entry(path.into()).or_default()[side] = Some(s.clone()),
        _ => return None,
    }
    Some(())
}

fn xml_fields(c: &Value, compare: bool, known: bool) -> Option<Vec<Field>> {
    let keys = if compare || !known {
        &["mine", "new"][..]
    } else {
        &["mine", "new", "old"][..]
    };
    if !keys.iter().any(|&k| c[k].is_object() || c[k].is_array()) {
        return None;
    }
    let mut leaves = Leaves::new();
    for (side, &key) in keys.iter().enumerate() {
        if !c[key].is_null() {
            collect(&c[key], "", side, &mut leaves)?;
        }
    }
    let mut fields = Vec::new();
    for (path, [mine, ferny, old]) in leaves {
        if mine == ferny {
            continue;
        }
        if path.is_empty()
            && [mine.as_deref(), ferny.as_deref()]
                .iter()
                .all(|s| s.unwrap_or_default().is_empty())
        {
            continue;
        }
        fields.push(Field {
            key: setting(&format!("{}{path}", txt(&c["key"]))),
            mine: display(mine.as_deref()),
            ferny: display(ferny.as_deref()),
            old: if known {
                display(old.as_deref())
            } else {
                "Unknown".into()
            },
        });
    }
    (!fields.is_empty()).then_some(fields)
}

pub(super) fn fields(c: &Value, compare: bool, known: bool) -> Vec<Field> {
    if txt(&c["file"]).ends_with(".xml") {
        if let Some(fields) = xml_fields(c, compare, known) {
            return fields;
        }
    }
    let plain = |value: &Value| match value {
        Value::Null | Value::String(_) => display(value.as_str()),
        other => other.to_string(),
    };
    vec![Field {
        key: setting(txt(&c["key"])),
        mine: plain(&c["mine"]),
        ferny: plain(&c["new"]),
        old: if known {
            plain(&c["old"])
        } else {
            "Unknown".into()
        },
    }]
}
