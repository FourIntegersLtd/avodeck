// Sizes on the S11 board, shared by the board and the parts drawn on it (gaps, series, motion). Pixels.
export const HEAD = 200; // lane name column (140 on a narrow screen)
export const CARD = 156; // card width
export const GAP = 10; // space kept between cards in a row
export const ROW = 64; // card row height; a card is ROW - 6 tall (at least 52px)
export const CHIP_ROW = 60; // the row of "+n" marks
export const CHIP = 64; // a "+n" mark
export const MARKED_CHIP = 220; // a "+n" mark that also says to check the date (its width in understand.css)

/** Where a "+n" mark stands: under its entries, never off either edge. */
export const chipLeft = (x: number, track: number, marked: boolean) => Math.max(0, Math.min(x, track - (marked ? MARKED_CHIP : CHIP)));
