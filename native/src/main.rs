#![cfg_attr(
    all(windows, not(debug_assertions), not(feature = "benchmark")),
    windows_subsystem = "windows"
)]
mod engine;
mod fast;
mod library;
mod lists;
mod migration;
mod pack;
mod platform;
mod presets;
mod transfers;
mod ugc;
mod upgrade;

include!("scanner.rs");
mod commands;
mod dialogs;
mod icons;
#[cfg(test)]
mod native_tests;
mod scene;
mod state;
mod ui;
use scene::Art;
fn main() {
    if cfg!(feature = "benchmark") && platform::fixture().is_none() {
        panic!("Desktop tests require an isolated profile")
    }
    if std::env::args_os()
        .nth(1)
        .is_some_and(|v| v == "--steam-ugc")
    {
        ugc::helper();
        return;
    }
    let start = || -> anyhow::Result<()> {
        if platform::fixture().is_none() {
            platform::single_instance()?;
        }
        ui::run().map_err(|e| anyhow::anyhow!("{e}"))
    };
    if let Err(e) = start() {
        rfd::MessageDialog::new()
            .set_title("Progression Launcher")
            .set_description(format!("{e:#}"))
            .show();
    }
}
fn art(asset: Art) -> image::RgbaImage {
    use Art::*;
    macro_rules! generated {
        ($name:literal) => {
            include_bytes!(concat!(env!("OUT_DIR"), "/", $name, ".png"))
        };
    }
    macro_rules! icon {
        ($name:literal) => {
            include_bytes!(concat!("../../assets/", $name, ".png"))
        };
    }
    let bytes: &[u8] = match asset {
        Symbol(icon, color) => return icons::draw(icon, color),
        Play | Up | Down | SortUp | SortDown => {
            let play = asset == Play;
            let rgb = if play {
                [33, 27, 18]
            } else if matches!(asset, SortUp | SortDown) {
                [221, 226, 230]
            } else {
                [159, 122, 56]
            };
            let (w, h) = if play { (14, 16) } else { (6, 5) };
            return image::RgbaImage::from_fn(w, h, |x, y| {
                let mut alpha = 0;
                for i in 0..16 {
                    let u = (x as f32 + (i % 4) as f32 / 4.) / w as f32;
                    let v = (y as f32 + (i / 4) as f32 / 4.) / h as f32;
                    let inside = if play {
                        u * 0.51 + (v - 0.5).abs() < 0.49 && u > 0.025
                    } else {
                        (u - 0.5).abs() * 2.
                            < if matches!(asset, Down | SortDown) {
                                1. - v
                            } else {
                                v
                            }
                    };
                    if inside {
                        alpha += 1
                    }
                }
                image::Rgba([rgb[0], rgb[1], rgb[2], (alpha * 255 / 16) as u8])
            });
        }
        Narrow => generated!("hero960"),
        Medium => generated!("hero1120"),
        Normal => generated!("hero1360"),
        Wide => generated!("hero1600"),
        Large => generated!("hero1920"),
        Logo => generated!("logo"),
        Preview(_) => unreachable!(),
        WorkshopDual => icon!("steam-dual"),
        Absent => icon!("steam-missing"),
        Missing => icon!("missing"),
        Brew => icon!("homebrew"),
        Disabled => icon!("disabled"),
        Unpacked => icon!("unpacked"),
        Repair => icon!("resubscribe"),
        Waiting => icon!("waiting"),
        Download => icon!("download"),
        Extras => icon!("extras"),

        Check => icon!("check"),
        Caution => icon!("caution"),
        Game => icon!("game"),
        Folder => icon!("local"),
        Dual => icon!("local-dual"),
        Steam => icon!("steam"),
        Refresh => icon!("refresh"),
        Change => icon!("changed"),
    };
    image::load_from_memory(bytes).unwrap().into_rgba8()
}
