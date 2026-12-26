# Dimensions 3D

Dimensions 3D is an IngeTrazo plugin that turns measurements, callouts,
native 2D dimensions, and groups of lines into solid 3D geometry. Lines,
arrows, symbols, frames, and text all have real width and height, so the
annotation remains visible and exportable in 3D environments and viewers,
including GLB workflows.

The panel is pinned in the IngeTrazo plugin windows. It is the only
configuration field: creating or converting an annotation does not open a
second configuration dialog. Its controls are arranged in three columns,
so the panel stays short; only the leader text field and the status line
use the full panel width.

Tested on IngeTrazo 0.6.6.

<img width="648" height="720" alt="dim" src="https://github.com/user-attachments/assets/e7e001af-783c-49e2-84da-071591c44784" />

## Features

- Create 3D length, area, and volume measurements from selected edges,
  faces, or solid groups, with an optional total for the selection.
- Convert a selected native 2D dimension into a solid 3D dimension while
  keeping the original 2D dimension.
- Convert a selected group of lines, or loose lines, into a solid 3D leader
  line.
- Create editable 3D callouts with leader lines and multiline text.
- Edit the text of a generated leader or callout, with several lines allowed.
- Move only the text of a generated leader, move the leader as a whole,
  or move one vertex. The move is stored with the leader and survives
  updating, saving, and reopening the file.
- Update generated measurements and converted annotations from the current
  panel settings. Updating a selected leader applies the panel settings to
  that leader; updating with no selection rebuilds each generated group with
  its own stored settings.
- Convert a selected leader to another leader shape without recreating it.

## Leader patterns

The start and end patterns of a leader line are chosen independently:

- None
- Rectangle
- Rounded rectangle
- Ellipse
- Open arrow
- Closed arrow
- Open dot
- Closed dot
- Bracket
- Brace
- Parenthesis
- Bar

Pattern settings belong specifically to the leader line. Dimension lines
keep closed arrows at both ends and do not use the leader patterns.

Frames and embrace patterns are sized from the measured text, including
multiline text blocks, so the text fits inside its frame or between its
embrace symbols. The text margin, frame line width, and symbol scale are
configurable. The brace is drawn as a smooth sampled curve.

Bracket, brace, parenthesis, and bar can embrace the text as a start and
end pair (**Start and end (pair)**), or show the start symbol only
(**Start only**), before the text, with no closing symbol after it.

The frame background can be filled with a chosen color; choosing a frame
fill color turns the fill on. The fill is clipped by the pattern shape:
its edge follows the brace or parenthesis curve, the bracket spine, or
the bar, and it reaches the extremes of the symbol, so no part of the
pattern is left outside the filled field. In a rectangle, rounded
rectangle, or ellipse, the fill reaches the inner extremes of the frame.
The frame fill clearance sets the minimum gap kept between the text and
the edge of the fill, as a multiple of the text height; a larger clearance
grows the pattern with it, so the fill never escapes the shape that clips
it.

The full opening angle of open and closed arrows is configurable. It starts
at 18.2 degrees and changes the arrow base width while keeping the arrow
length.

The start arrow and the end arrow can independently be kept normal to the
reference plane or follow the real leader segment in space. The origin
arrow stays attached to the first leader segment and does not deviate when
the text is moved.

## Leader shapes

- **Straight** draws the leader through its stored vertices.
- **Sectionable lines** divides the leader into separate solid sections with
  configurable section length and gap, measured along the leader path.
- **Tangential curve** draws a curve through the leader vertices, tangent
  at the origin and at the text. Curve bulge and curve segments control its
  offset and sampling.
- **Hidden (arrows only)** hides the leader line and keeps only the end
  symbols and text.

## Text and dimensions

- Multiline leader and callout text, with CAD-style text justification:
  the nine attachment points TL, TC, TR, ML, MC, MR, BL, BC, and BR, plus
  full justification.
- Configurable text height, text extrusion, and font. An empty or system
  default font from a converted 2D dimension is replaced by a usable font
  instead of failing to create 3D text.
- Configurable line width and line height for the solid annotation lines.
- Units can follow the system units, be omitted, or be set explicitly, with
  a configurable number of decimal places.
- Offset places a dimension outside the measured object with positive
  values and inside it with negative values.
- The baseline under the measure text can be absent, complete, or
  interrupted under the projection of the text.
- Annotation color can be a custom color or the layer color, and the
  generated annotation can be placed on a chosen layer.

## Dimension styles

A dimension style stores the panel preferences, including its XY, XZ, or YZ
style plane. Styles are saved in the specific IngeTrazo file, never in the
program: the panel follows the active document, and a style saved in one
file does not appear in another file. Save the file to keep its styles with
it.

Styles can be saved, applied, and deleted in the panel. The Default style
cannot be overwritten or deleted. A style can also be exported to a JSON
file and imported into another file; importing writes the style only into
the current file.

## Installation

Copy `dimensions_3d.py` into one of the IngeTrazo plugin folders:

- `C:\Program Files\IngeTrazo\_internal\plugins`
- `C:\Users\User\AppData\Roaming\ingetrazo\plugins`

Restart IngeTrazo. The Dimensions 3D panel appears in the plugin windows,
and its commands are also available from the Extensions menu. Keep only one
copy of the plugin installed: if an older copy exists in the other plugin
folder, remove it so two versions do not compete for the panel.

## Usage

1. Open the Dimensions 3D panel and configure the style, patterns, leader
   shape, text, and line settings.
2. Select edges, faces, or solid groups and choose **Create 3D
   measurements**, or select geometry and choose **Create 3D callout**.
3. To convert existing annotation, select a native 2D dimension and choose
   **Convert selected 2D dimension to 3D**, or select a group of lines and
   choose **Convert line group to 3D leader line**.
4. To change a generated leader, select it, load it with **Load selected
   leader**, adjust the text or settings, and use **Apply move**,
   **Convert selected leader**, or **Update 3D measurements**.

## License

GPL-3.0-or-later. See the SPDX identifier at the top of `dimensions_3d.py`.

## Credits

Concept, design direction, and testing by Arthur. Implementation by Muse.
Built for IngeTrazo.
