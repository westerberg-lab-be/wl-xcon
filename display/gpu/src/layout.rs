// The one buffer the drawer reads (`shaders/draw.wgsl`'s `data`), word by word: the panel, its
// viewports, the calibration's conversion and tables, the patches, then each item at a fixed
// stride, then the shapes' points and the transfer tables. Every name here is a word offset or a
// kind number. `build.rs` includes this file and writes each name into the shader as a WGSL
// `const`, so the host and the shader read one definition.

macro_rules! words {
    ($($(#[$doc:meta])* $name:ident = $value:expr;)*) => {
        $($(#[$doc])* pub const $name: u32 = $value;)*
        /// Every name, for `build.rs` to write into the shader.
        pub const ALL: &[(&str, u32)] = &[$((stringify!($name), $value)),*];
    };
}

words! {
    /// `exact.SUPERSAMPLE`: each pixel sampled on a 4 × 4 grid.
    SS = 4;
    /// The viewports a setup has at most: one (direct) or two (the stereoscope).
    MAX_VIEWPORTS = 2;

    // ---- the header ----
    H_PANEL_W = 0;
    H_PANEL_H = 1;
    H_VIEWPORTS = 2;
    H_ITEMS = 3;
    /// The word the first item starts at.
    H_ITEM0 = 4;
    /// Per channel (red, green, blue): the word its table starts at and its point count; the
    /// table is the levels, then the fractions.
    H_TRANSFER = 5;
    /// The primaries' inverse, row-major: CIE XYZ to red, green and blue weights.
    H_TO_WEIGHTS = 11;
    /// The task patch and the flip patch: x0, y0, x1, y1 in panel pixels, then its level (0 or 1).
    H_TASK = 20;
    H_FLIP = 25;
    /// The first viewport.
    H_VP0 = 30;
    VP_STRIDE = 12;

    // ---- a viewport ----
    V_X0 = 0;
    V_W = 1;
    V_H = 2;
    V_PITCH_X = 3;
    V_PITCH_Y = 4;
    V_DISTANCE = 5;
    V_AHEAD_X = 6;
    V_AHEAD_Y = 7;
    /// Its eye's background, CIE XYZ (three words).
    V_BACKGROUND = 8;

    // ---- an item ----
    I_SHAPE = 0;
    I_COMBINE = 1;
    I_FILL = 2;
    I_EDGE = 3;
    I_APPLIES = 4;
    I_OUTLINE = 5;
    /// Its points (a polygon's vertices or a path's), as x, y pairs: the word they start at and
    /// their count.
    I_POINTS = 6;
    I_NPOINTS = 7;
    /// The shape's two numbers (see `pack::shape_words`).
    I_P0 = 8;
    I_P1 = 9;
    /// The edge's width or sigma.
    I_EDGE_P = 10;
    I_OPACITY = 11;
    I_COS = 12;
    I_SIN = 13;
    /// An absolute light (three words) or a Weber contrast.
    I_LIGHT = 14;
    I_WEBER = 17;
    /// A grating's cycles per degree, its phase at local w = 0 this frame (radians), its Michelson
    /// contrast, whether it declares a mean, and the mean (three words).
    I_SF = 18;
    I_PHASE0 = 19;
    I_MICHELSON = 20;
    I_HAS_MEAN = 21;
    I_MEAN = 22;
    /// The outline's width and light (three words).
    I_OUTLINE_W = 25;
    I_OUTLINE_XYZ = 26;
    /// Per viewport: its direction c and its own rightward and upward axes ex and ey in that eye
    /// (nine words each).
    I_FRAME = 29;
    /// Per viewport: the pixels of that viewport it can change, x0, y0, x1, y1 (four words each);
    /// empty (x0 = x1) where that eye does not see it or it is off the panel.
    I_BOUNDS = 47;
    ITEM_STRIDE = 56;

    // ---- kinds ----
    SHAPE_CIRCLE = 0;
    SHAPE_ELLIPSE = 1;
    SHAPE_RECT = 2;
    SHAPE_CROSS = 3;
    SHAPE_POLYGON = 4;
    SHAPE_RING = 5;
    SHAPE_PATH = 6;
    SHAPE_WHOLE = 7;

    COMBINE_COVER = 0;
    COMBINE_ADD = 1;
    COMBINE_WINDOW = 2;
    COMBINE_SCOTOMA = 3;
    COMBINE_MULTIPLY = 4;

    FILL_XYZ = 0;
    FILL_WEBER = 1;
    FILL_GRATING = 2;
    /// A window's or a scotoma's: it draws no light of its own.
    FILL_NONE = 3;

    EDGE_HARD = 0;
    EDGE_RAISED_COSINE = 1;
    EDGE_GAUSSIAN = 2;

    APPLIES_OPACITY = 0;
    APPLIES_CONTRAST = 1;
}
