// Bake the CSS mask and two gradients into narrow header strips. Keep the logo
// separate so it always maintains its aspect ratio. No browser or runtime SVGs.
use image::{
    imageops::{self, FilterType::Lanczos3},
    Rgb, RgbImage, Rgba, RgbaImage,
};
use std::{env, path::PathBuf};

fn blend(a: [u8; 3], b: [u8; 3], alpha: f32) -> [u8; 3] {
    std::array::from_fn(|i| {
        (a[i] as f32 + (b[i] as f32 - a[i] as f32) * alpha.clamp(0., 1.)).round() as u8
    })
}

fn main() {
    let out = PathBuf::from(env::var_os("OUT_DIR").unwrap());
    println!("cargo:rerun-if-changed=art");
    println!("cargo:rerun-if-changed=build.rs");
    let src = image::open("art/Hero.png").unwrap().into_rgb8();
    let bg = [20, 31, 47];
    for (w, h) in [(960, 92), (1120, 92), (1360, 115), (1600, 126), (1920, 145)] {
        let width = w as f32;
        let narrow = w <= 1180;
        let art_w = if narrow {
            (0.57 * width).min(1.20 * width - 710.)
        } else {
            (0.66 * width)
                .min((0.55 * width).max(1.25 * width - 890.))
                .min(1200.)
        };
        let fade_start = if narrow {
            0.43 * width
        } else {
            (0.52 * width).min(940.)
        };
        let fade_end = if narrow {
            0.57 * width
        } else {
            (0.66 * width).min(1200.)
        };
        let aw = (art_w * 1.5).round() as u32;
        let ah = (aw as f32 * 1240. / 3840.).round() as u32;
        let art = imageops::resize(&src, aw, ah, Lanczos3);
        let bh = h * 3 / 2;
        let top = ((ah - bh) as f32 * 0.28).round() as u32;
        let banner = RgbImage::from_fn(w * 3 / 2, bh, |x, y| {
            let u = x as f32 / 1.5;
            let t = u / width;
            let v = y as f32 / bh as f32;
            let base = if t < 0.44 {
                blend([14, 20, 28], [11, 23, 27], t / 0.44)
            } else {
                blend([11, 23, 27], bg, (t - 0.44) / 0.32)
            };
            let fade = 1. - (v / 0.22).min((1. - v) / 0.32).clamp(0., 1.);
            let color = if x < aw {
                blend(art.get_pixel(x, y + top).0, bg, fade)
            } else {
                blend(base, bg, fade)
            };
            Rgb(blend(base, color, (fade_end - u) / (fade_end - fade_start)))
        });
        banner.save(out.join(format!("hero{w}.png"))).unwrap();
    }
    let logo = image::open("art/Logo.png").unwrap().into_rgba8();
    let mut shadow = RgbaImage::new(1072, 186);
    for (x, y, p) in logo.enumerate_pixels() {
        shadow.put_pixel(x + 20, y + 26, Rgba([0, 0, 0, p[3]]));
    }
    let mut logo_img = imageops::blur(&shadow, 7.);
    imageops::overlay(&mut logo_img, &logo, 20, 20);
    logo_img.save(out.join("logo.png")).unwrap();

    if env::var("CARGO_CFG_TARGET_OS").unwrap() == "windows" {
        println!("cargo:rerun-if-changed=../assets/launcher.ico");
        winresource::WindowsResource::new()
            .set_icon("../assets/launcher.ico")
            .set("ProductName", "Progression Launcher")
            .set("FileDescription", "Progression Launcher")
            .compile()
            .unwrap();
    }
}
