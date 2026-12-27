//! Where the flyout stands: beside the icon, inside the part of the screen that the taskbar leaves free.

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Area {
    pub x: f64,
    pub y: f64,
    pub width: f64,
    pub height: f64,
}

/// All numbers in physical pixels. `icon` is None when Windows does not say where it is: the corner by the clock.
pub fn flyout(icon: Option<Area>, work: Area, width: f64, height: f64, margin: f64) -> Area {
    let width = width.min(work.width - 2.0 * margin).max(1.0);
    let height = height.min(work.height - 2.0 * margin).max(1.0);
    let (left, right) = (work.x + margin, work.x + work.width - margin - width);
    let (top, bottom) = (work.y + margin, work.y + work.height - margin - height);
    let (x, y) = match icon {
        None => (right, bottom),
        Some(icon) => (
            icon.x + icon.width / 2.0 - width / 2.0,
            if icon.y + icon.height / 2.0 < work.y + work.height / 2.0 { top } else { bottom },
        ),
    };
    Area { x: x.min(right).max(left).round(), y: y.round(), width: width.round(), height: height.round() }
}

#[cfg(test)]
mod tests {
    use super::*;

    const WORK: Area = Area { x: 0.0, y: 0.0, width: 1920.0, height: 1032.0 };

    fn icon(x: f64, y: f64) -> Option<Area> {
        Some(Area { x, y, width: 24.0, height: 48.0 })
    }

    #[test]
    fn above_the_taskbar_and_inside_the_screen() {
        assert_eq!(
            flyout(icon(1700.0, 1032.0), WORK, 368.0, 500.0, 12.0),
            Area { x: 1528.0, y: 520.0, width: 368.0, height: 500.0 }
        );
        assert_eq!(flyout(icon(1890.0, 1032.0), WORK, 368.0, 500.0, 12.0).x, 1540.0);
        assert_eq!(flyout(icon(0.0, 1032.0), WORK, 368.0, 500.0, 12.0).x, 12.0);
        assert_eq!(flyout(None, WORK, 368.0, 500.0, 12.0), Area { x: 1540.0, y: 520.0, width: 368.0, height: 500.0 });
    }

    #[test]
    fn taskbar_at_the_top_and_a_second_screen_on_the_left() {
        let work = Area { x: -2560.0, y: 48.0, width: 2560.0, height: 1392.0 };
        assert_eq!(
            flyout(icon(-100.0, 0.0), work, 368.0, 500.0, 12.0),
            Area { x: -380.0, y: 60.0, width: 368.0, height: 500.0 }
        );
    }

    #[test]
    fn a_tall_flyout_is_cut_to_the_screen() {
        let area = flyout(icon(1700.0, 1032.0), WORK, 368.0, 5000.0, 12.0);
        assert_eq!((area.y, area.height), (12.0, 1008.0));
    }
}
