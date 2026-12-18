//! Small two-pixel line icons. Draw once per color at twice the display resolution.
use tiny_skia::{LineCap, LineJoin, Paint, PathBuilder, Pixmap, Stroke, Transform};

#[derive(Clone, Copy, PartialEq, Eq, Hash, Debug)]
pub enum Icon {
    Settings,
    Folder,
    Layers,
    Tools,
    Backup,
    Plus,
    Minus,
    Replace,
    Link,
    External,
    Trash,
    Pin,
    Disable,
    Reset,
    Download,
    Save,
    Files,
    Check,
    Search,
    Edit,
    Copy,
    History,
    Close,
    Left,
    Arrow,
    Game,
    Cloud,
    Info,
    Box,
}
pub fn draw(icon: Icon, rgb: u32) -> image::RgbaImage {
    use Icon::*;
    let mut path = PathBuilder::new();
    fn line(p: &mut PathBuilder, coords: &[(i32, i32)]) {
        for (i, &(x, y)) in coords.iter().enumerate() {
            if i == 0 {
                p.move_to(x as f32, y as f32)
            } else {
                p.line_to(x as f32, y as f32)
            }
        }
    }
    let p = &mut path;
    match icon {
        Settings => {
            for (y, x) in [(5, 8), (12, 16), (19, 10)] {
                line(p, &[(2, y), (x - 2, y)]);
                p.push_circle(x as f32, y as f32, 2.2);
                line(p, &[(x + 2, y), (22, y)])
            }
        }
        Folder => line(
            p,
            &[(2, 19), (2, 5), (9, 5), (12, 8), (22, 8), (22, 19), (2, 19)],
        ),
        Layers => {
            line(p, &[(2, 7), (12, 2), (22, 7), (12, 12), (2, 7)]);
            for y in [12, 17] {
                line(p, &[(2, y), (12, y + 5), (22, y)])
            }
        }
        Tools => {
            p.push_circle(12., 12., 7.);
            p.push_circle(12., 12., 2.5);
            for i in 0..8 {
                let (s, c) = (i as f32 * std::f32::consts::FRAC_PI_4).sin_cos();
                p.move_to(12. + 7. * c, 12. + 7. * s);
                p.line_to(12. + 10. * c, 12. + 10. * s)
            }
        }
        Backup => {
            line(p, &[(3, 4), (21, 4), (21, 9), (3, 9), (3, 4)]);
            line(p, &[(5, 10), (5, 20), (19, 20), (19, 10)]);
            line(p, &[(10, 13), (14, 13)])
        }
        Plus | Minus => {
            line(p, &[(5, 12), (19, 12)]);
            if icon == Plus {
                line(p, &[(12, 5), (12, 19)])
            }
        }
        Replace => {
            line(p, &[(3, 8), (20, 8), (16, 4)]);
            line(p, &[(21, 16), (4, 16), (8, 20)])
        }
        Link => {
            line(p, &[(8, 16), (16, 8)]);
            p.move_to(7., 10.);
            p.cubic_to(-4., 20., 6., 28., 14., 17.);
            p.move_to(17., 14.);
            p.cubic_to(28., 4., 18., -4., 10., 7.)
        }
        External => {
            line(p, &[(10, 5), (4, 5), (4, 20), (19, 20), (19, 14)]);
            line(p, &[(11, 13), (21, 3), (14, 3)]);
            line(p, &[(21, 3), (21, 10)])
        }
        Trash => {
            line(p, &[(3, 6), (21, 6)]);
            line(p, &[(6, 7), (7, 21), (17, 21), (18, 7)]);
            line(p, &[(9, 5), (9, 3), (15, 3), (15, 5)]);
            line(p, &[(10, 10), (10, 17)]);
            line(p, &[(14, 10), (14, 17)])
        }
        Check => line(p, &[(4, 12), (10, 18), (20, 6)]),
        Pin => {
            line(
                p,
                &[
                    (14, 3),
                    (21, 10),
                    (18, 10),
                    (13, 15),
                    (12, 19),
                    (5, 12),
                    (9, 11),
                    (14, 6),
                    (14, 3),
                ],
            );
            line(p, &[(8, 16), (3, 21)])
        }
        Disable => {
            p.push_circle(12., 12., 9.);
            line(p, &[(6, 6), (18, 18)])
        }
        Reset | History => {
            p.move_to(4., 8.);
            p.cubic_to(10., -3., 24., 4., 21., 15.);
            p.cubic_to(19., 23., 8., 24., 4., 16.);
            line(p, &[(3, 3), (3, 9), (9, 9)]);
            if icon == History {
                line(p, &[(12, 7), (12, 12), (16, 14)])
            }
        }
        Download => {
            line(p, &[(12, 3), (12, 15)]);
            line(p, &[(7, 10), (12, 15), (17, 10)]);
            line(p, &[(3, 15), (3, 20), (21, 20), (21, 15)])
        }
        Save => {
            line(p, &[(4, 3), (16, 3), (21, 8), (21, 21), (4, 21), (4, 3)]);
            line(p, &[(8, 4), (8, 9), (15, 9), (15, 4)]);
            line(p, &[(8, 20), (8, 14), (16, 14), (16, 20)])
        }
        Files | Copy => {
            line(p, &[(8, 8), (21, 8), (21, 21), (8, 21), (8, 8)]);
            line(p, &[(4, 16), (3, 16), (3, 3), (16, 3), (16, 4)])
        }
        Search => {
            p.push_circle(10., 10., 7.);
            line(p, &[(15, 15), (21, 21)])
        }
        Edit => line(p, &[(3, 21), (5, 15), (17, 3), (21, 7), (9, 19), (3, 21)]),
        Close => {
            line(p, &[(5, 5), (19, 19)]);
            line(p, &[(5, 19), (19, 5)])
        }
        Left | Arrow => {
            line(p, &[(3, 12), (21, 12)]);
            if icon == Arrow {
                line(p, &[(15, 6), (21, 12), (15, 18)])
            } else {
                line(p, &[(9, 6), (3, 12), (9, 18)])
            }
        }
        Game => {
            line(p, &[(4, 4), (20, 4), (20, 17), (4, 17), (4, 4)]);
            line(p, &[(12, 17), (12, 21)]);
            line(p, &[(8, 21), (16, 21)])
        }
        Cloud => {
            p.move_to(6., 18.);
            p.cubic_to(0., 18., 0., 10., 5., 10.);
            p.cubic_to(6., 1., 17., 2., 18., 10.);
            p.cubic_to(24., 10., 24., 18., 18., 18.);
            p.close()
        }
        Info => {
            p.push_circle(12., 12., 9.);
            line(p, &[(12, 11), (12, 16)]);
            line(p, &[(12, 7), (12, 7)])
        }
        Box => {
            line(
                p,
                &[
                    (3, 7),
                    (12, 2),
                    (21, 7),
                    (21, 17),
                    (12, 22),
                    (3, 17),
                    (3, 7),
                    (12, 12),
                    (21, 7),
                ],
            );
            line(p, &[(12, 12), (12, 22)])
        }
    }
    let mut bitmap = Pixmap::new(48, 48).unwrap();
    let mut paint = Paint::default();
    paint.set_color_rgba8((rgb >> 16) as u8, (rgb >> 8) as u8, rgb as u8, 255);
    let style = Stroke {
        width: 1.9,
        line_cap: LineCap::Round,
        line_join: LineJoin::Round,
        ..Default::default()
    };
    bitmap.stroke_path(
        &path.finish().unwrap(),
        &paint,
        &style,
        Transform::from_scale(2., 2.),
        None,
    );
    image::RgbaImage::from_fn(48, 48, |x, y| {
        image::Rgba([
            (rgb >> 16) as u8,
            (rgb >> 8) as u8,
            rgb as u8,
            bitmap.pixel(x, y).unwrap().alpha(),
        ])
    })
}
