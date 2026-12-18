#include "lcd_init.h"
#include "spi.h"
#include "delay.h"

/*==============================================================================
 * ST7789 low-level driver.  Register semantics follow the ST7789V datasheet
 * V1.2: CASET 2Ah column address / RASET 2Bh row address / RAMWR 2Ch write
 * GRAM / MADCTL 36h access direction / VSCRDEF 33h scroll area definition
 * (TFA, VSA, BFA) / VSCSAD 37h scroll start line / 10h,11h sleep / 28h,29h
 * display off/on / 20h,21h inversion off/on / 38h,39h idle mode / 30h partial
 * display area / 12h,13h partial display mode on/off.
 *
 * Ported from ECG-IoT User/Drv/LCD/lcd_init.c (GCC).
 * Changes for ECG-Gen (ARMCC 5, bare-metal HAL):
 *   - Comments translated to English and re-indented to 4 spaces.
 *   - Uses the pin macros of lcd_init.h, which now come from the CubeMX
 *     labels LCD_RST / LCD_DC (Core/Inc/main.h).
 *   - delay_ms() is the DWT/HAL_Delay version in App/Drv/LCD/delay.c.
 *   - The SPI handle is the CubeMX hspi5 (Core/Src/spi.c), 21 Mbit/s.
 *   - No logic changes.  LCD_WriteBytes() still sends at most 32000 bytes
 *     per HAL call (HAL length is uint16_t).
 *============================================================================*/

/* ---------------- GRAM / orientation ----------------
 * Controller GRAM is 240 columns x 320 lines; the glass only shows 240 x 240:
 *   - glass row r always shows GRAM line r, r = 0..239; lines 240..319 are
 *     off screen.  Orientation 0 shows them without offset (verified on the
 *     sibling board).
 *   - MADCTL decides which GRAM column/line the CASET / RASET addresses
 *     reach (datasheet V1.2 Fig.33): MV=0 maps CASET -> column, RASET -> line;
 *     MV=1 maps CASET -> line (0..319), RASET -> column (0..239).  MY flips the
 *     line axis, MX flips the column axis.
 *   The orientation table:
 *      rot | MADCTL | x_off | y_off | view
 *       0   |  00h   |   0   |   0   | upright (example default)
 *       1   |  C0h   |   0   |  80   | rotated 180 degrees
 *       2   |  60h   |   0   |   0   | landscape, panel turned CCW 90
 *       3   |  A0h   |  80   |   0   | landscape, panel turned CW 90
 *   GRAM content is not rotated by MADCTL; the caller redraws after a change.
 *   Hardware scrolling is only implemented for orientation 0. */

/* ---------------- Orientation ---------------- */
#define MADCTL_MY   0x80u
#define MADCTL_MX   0x40u
#define MADCTL_MV   0x20u

typedef struct
{
    uint8_t madctl;      /* 36h parameter */
    uint8_t x_off;       /* CASET address of logical x = 0 */
    uint8_t y_off;       /* RASET address of logical y = 0 */
} LCD_RotCfg_t;

static const LCD_RotCfg_t s_rot[4] = {
    /* madctl  x_off  y_off */
    { 0x00u,    0u,    0u },   /* 0: portrait (verified on the panel)     */
    { 0xC0u,    0u,   80u },   /* 1: portrait, rotated 180 degrees        */
    { 0x60u,    0u,    0u },   /* 2: landscape (panel turned CCW 90)      */
    { 0xA0u,   80u,    0u },   /* 3: landscape (panel turned CW 90)       */
};

static uint8_t s_rotation;     /* current orientation (0..3), reset in LCD_Init */

/* ---------------- Scroll state (set by LCD_ScrollArea) ---------------- */
static uint8_t  s_sc_on;      /* 1 = scroll area defined */
static int16_t  s_sc_c1;      /* scroll area start (logical coordinate along the scroll axis) */
static uint16_t s_sc_len;     /* scroll area length in pixels */
static uint16_t s_sc_off;     /* current scroll offset */
static uint16_t s_sc_rlo;     /* GRAM line of the first scroll line */
static int8_t   s_sc_sign;    /* +1: logical coordinate grows with GRAM line; -1: MY=1 */

/* ---------------- Bus ---------------- */

/* Block send.  HAL's length parameter is uint16_t, so blocks over 32000
 * bytes are split.  The timeout is estimated from the byte count (about
 * 280 bytes/ms at 22.5 MHz) plus 10 ms margin. */
#define LCD_SPI_CHUNK       32000u
#define LCD_SPI_TIMEOUT(n)  ((uint32_t)((n) / 2000u) + 10u)

void LCD_WriteBytes(const uint8_t *buf, uint32_t len)
{
    while (len != 0u)
    {
        uint16_t n = (len > LCD_SPI_CHUNK) ? (uint16_t)LCD_SPI_CHUNK : (uint16_t)len;
        (void)HAL_SPI_Transmit(&hspi5, (uint8_t *)buf, n, LCD_SPI_TIMEOUT(n));
        buf += n;
        len -= n;
    }
}

/* Legacy single-byte interface: one HAL call per byte is expensive; new
 * code uses LCD_WriteBytes(). */
void LCD_Writ_Bus(uint8_t dat)
{
    LCD_WriteBytes(&dat, 1u);
}

void LCD_WriteCmd(uint8_t cmd, const uint8_t *par, uint8_t n)
{
    LCD_DC_Clr();                     /* D/C low: command */
    LCD_WriteBytes(&cmd, 1u);
    LCD_DC_Set();                     /* D/C high: parameters */
    if (n != 0u) LCD_WriteBytes(par, n);
}

void LCD_WR_DATA8(uint8_t dat)
{
    LCD_WriteBytes(&dat, 1u);
}

void LCD_WR_DATA(uint16_t dat)
{
    uint8_t buf[2];

    buf[0] = (uint8_t)(dat >> 8);     /* high byte first */
    buf[1] = (uint8_t)dat;
    LCD_WriteBytes(buf, 2u);
}

void LCD_WR_REG(uint8_t dat)
{
    LCD_DC_Clr();
    LCD_WriteBytes(&dat, 1u);
    LCD_DC_Set();
}

/* ---------------- Address window / pixel writes ---------------- */

/* Set the address window (inclusive), clipped to the panel.  Returns 0 when
 * the whole block is off screen (nothing sent).  Pixels sent past the clipped
 * window wrap to its top-left corner, so callers send pixels for the clipped
 * size; the drawing functions below do so. */
uint8_t LCD_Address_Set(uint16_t x1, uint16_t y1, uint16_t x2, uint16_t y2)
{
    uint8_t par[4];
    int16_t cx1 = (int16_t)x1, cy1 = (int16_t)y1;
    int16_t cx2 = (int16_t)x2, cy2 = (int16_t)y2;

    /* Clip in logical coordinates first (negative arguments arrive as
     * uint16_t and read back negative as int16_t), then add orientation
     * offsets. */
    if (cx1 < 0) cx1 = 0;
    if (cy1 < 0) cy1 = 0;
    if (cx2 > (int16_t)LCD_W - 1) cx2 = LCD_W - 1;
    if (cy2 > (int16_t)LCD_H - 1) cy2 = LCD_H - 1;
    if (cx1 > cx2 || cy1 > cy2) return 0u;

    cx1 = (int16_t)(cx1 + s_rot[s_rotation].x_off);
    cx2 = (int16_t)(cx2 + s_rot[s_rotation].x_off);
    cy1 = (int16_t)(cy1 + s_rot[s_rotation].y_off);
    cy2 = (int16_t)(cy2 + s_rot[s_rotation].y_off);

    /* D/C low for the command, high for its parameters: each
     * "command + parameters" is two SPI transfers. */
    par[0] = (uint8_t)(cx1 >> 8);
    par[1] = (uint8_t)cx1;
    par[2] = (uint8_t)(cx2 >> 8);
    par[3] = (uint8_t)cx2;
    LCD_WriteCmd(0x2A, par, 4);       /* CASET: column range */

    par[0] = (uint8_t)(cy1 >> 8);
    par[1] = (uint8_t)cy1;
    par[2] = (uint8_t)(cy2 >> 8);
    par[3] = (uint8_t)cy2;
    LCD_WriteCmd(0x2B, par, 4);       /* RASET: line range */

    LCD_WriteCmd(0x2C, 0, 0);         /* RAMWR: following data goes into this window */
    return 1u;
}

void LCD_WritePixels(const uint16_t *px, uint32_t n)
{
    /* The MCU is little-endian (low byte first in memory) while the panel
     * wants the high byte first, so a small bounce buffer swaps the byte
     * order, 128 pixels at a time. */
    static uint8_t buf[2u * 128u];
    uint32_t i, k;

    while (n != 0u)
    {
        uint32_t m = (n > 128u) ? 128u : n;
        for (i = 0u, k = 0u; i < m; i++)
        {
            buf[k++] = (uint8_t)(px[i] >> 8);
            buf[k++] = (uint8_t)px[i];
        }
        LCD_WriteBytes(buf, 2u * m);
        px += m;
        n -= m;
    }
}

void LCD_WriteColor(uint16_t color, uint32_t n)
{
    /* Pre-fill the bounce buffer with one colour and send it repeatedly
     * instead of sending pixel by pixel. */
    static uint8_t buf[2u * 128u];
    uint32_t i;

    if (n == 0u) return;
    for (i = 0u; i < 128u; i++)
    {
        buf[2u * i]      = (uint8_t)(color >> 8);
        buf[2u * i + 1u] = (uint8_t)color;
    }
    while (n != 0u)
    {
        uint32_t m = (n > 128u) ? 128u : n;
        LCD_WriteBytes(buf, 2u * m);
        n -= m;
    }
}

/* ---------------- Initialisation ---------------- */

void LCD_Init(void)
{
    /* Voltage / gate / VCOM / gamma values measured to work on this panel
     * in the sibling project's example code. */
    static const uint8_t por   [5] = {0x0C, 0x0C, 0x00, 0x33, 0x33};      /* B2h porch */
    static const uint8_t pw2   [2] = {0xA4, 0xA1};                       /* D0h power control 2 */
    static const uint8_t gam_p [14] = {0xD0, 0x04, 0x0D, 0x11, 0x13, 0x2B, 0x3F,
                                       0x54, 0x4C, 0x18, 0x0D, 0x0B, 0x1F, 0x23};  /* E0h positive gamma */
    static const uint8_t gam_n [14] = {0xD0, 0x04, 0x0C, 0x11, 0x13, 0x2C, 0x3F,
                                       0x44, 0x51, 0x2F, 0x1F, 0x1F, 0x20, 0x23};  /* E1h negative gamma */
    uint8_t d;

    /* Hardware reset */
    LCD_RES_Clr();
    delay_ms(400);
    LCD_RES_Set();
    delay_ms(200);

    LCD_BLK_Set();                    /* backlight (not wired to the MCU: no-op) */
    delay_ms(100);

    LCD_WriteCmd(0x11, 0, 0);         /* SLPOUT: leave sleep */
    delay_ms(120);                    /* datasheet: wait 120 ms before other commands */

    s_rotation = 0u;                        /* back to portrait after init */
    d = s_rot[0].madctl;
    LCD_WriteCmd(0x36, &d, 1);              /* MADCTL: orientation 0, (0,0) top-left */
    s_sc_on = 0;

    d = 0x05; LCD_WriteCmd(0x3A, &d, 1);   /* COLMOD: 65K colours, 16 bit/pixel */
    LCD_WriteCmd(0xB2, por, 5);            /* porch */
    d = 0x35; LCD_WriteCmd(0xB7, &d, 1);   /* gate control */
    d = 0x19; LCD_WriteCmd(0xBB, &d, 1);   /* VCOM */
    d = 0x2C; LCD_WriteCmd(0xC0, &d, 1);   /* power control 1 */
    d = 0x01; LCD_WriteCmd(0xC2, &d, 1);   /* VDV / VRH defined by command 3 */
    d = 0x12; LCD_WriteCmd(0xC3, &d, 1);   /* VRH */
    d = 0x20; LCD_WriteCmd(0xC4, &d, 1);   /* VDV */
    d = 0x0F; LCD_WriteCmd(0xC6, &d, 1);   /* frame rate 60 Hz */
    LCD_WriteCmd(0xD0, pw2, 2);            /* power control 2 */
    LCD_WriteCmd(0xE0, gam_p, 14);         /* positive / negative gamma */
    LCD_WriteCmd(0xE1, gam_n, 14);

    LCD_WriteCmd(0x21, 0, 0);         /* INVON: the IPS panel needs inversion for true colours */
    LCD_WriteCmd(0x29, 0, 0);         /* DISPON: display on */
}

/* ---------------- Orientation ---------------- */

void LCD_SetRotation(uint8_t rot)
{
    uint8_t d;

    rot &= 3u;
    if (rot == s_rotation) return;

    /* TFA/VSA/BFA are GRAM line counts: leave scroll mode before rotating. */
    LCD_ScrollOff();

    s_rotation = rot;
    d = s_rot[rot].madctl;
    LCD_WriteCmd(0x36, &d, 1);

    /* GRAM content is not rotated; the caller redraws the screen. */
}

uint8_t LCD_GetRotation(void)
{
    return s_rotation;
}

/* ---------------- Hardware scrolling ----------------
 * The panel scans line by line from the top; line n shows GRAM line n
 * (GRAM has 320 lines, the glass shows the first 240).
 *   VSCRDEF (33h) splits the 320 lines into TFA fixed + VSA scrolling + BFA
 *   fixed (the sum must be 320); VSCSAD (37h) sets which GRAM line appears
 *   at the top of the scroll area.  Moving the picture needs only one 37h
 *   command; no GRAM pixel is rewritten.
 *   Example, whole-screen scroll: TFA=0, VSA=240, BFA=80.
 * The scroll axis is always the GRAM line axis: logical y in portrait
 * (orientations 0/1, MV=0), logical x in landscape (orientations 2/3, MV=1).
 * With MY=1 (orientations 1/3) the library converts the start line.
 *
 * Clearing a scroll area:
 *   LCD_ScrollArea(32, 207);   // scroll y = 32..207
 *   LCD_ScrollStart(offset);   // offset +1 moves the content up by 1 pixel
 *   LCD_ScrollOff();           // leave scroll mode
 * While scrolling, writes still use logical coordinates; the visual position
 * p in the scroll area shows what was written at LCD_ScrollMap(p). */

void LCD_ScrollArea(int16_t c1, int16_t c2)
{
    uint16_t bfa;
    uint8_t par[6];

    /* Clip to the screen; an empty range leaves scroll mode.  Both visible
     * axes are 240 pixels, c1 / c2 are logical coordinates along the scroll
     * axis (portrait y / landscape x). */
    if (c1 < 0) c1 = 0;
    if (c2 >= (int16_t)LCD_H) c2 = (int16_t)LCD_H - 1;
    if (c2 < c1)
    {
        LCD_ScrollOff();
        return;
    }

    s_sc_c1  = c1;
    s_sc_len = (uint16_t)(c2 - c1 + 1);
    s_sc_on  = 1;

    /* Logical coordinate -> GRAM line: the scroll axis is x when MV=1 and y
     * when MV=0 (the glass shows GRAM lines 0..239 in both cases).  With
     * MY=1 GRAM line = 239 - logical coordinate, so the scroll start line
     * flips. */
    if ((s_rot[s_rotation].madctl & MADCTL_MY) != 0u)
    {
        s_sc_rlo  = (uint16_t)(LCD_H - 1 - c2);
        s_sc_sign = -1;
    }
    else
    {
        s_sc_rlo  = (uint16_t)c1;
        s_sc_sign = 1;
    }

    bfa = (uint16_t)(LCD_GRAM_LINES - s_sc_rlo - s_sc_len);  /* everything below is bottom fixed area */
    par[0] = (uint8_t)(s_sc_rlo >> 8);  par[1] = (uint8_t)s_sc_rlo;
    par[2] = (uint8_t)(s_sc_len >> 8);  par[3] = (uint8_t)s_sc_len;
    par[4] = (uint8_t)(bfa >> 8);       par[5] = (uint8_t)bfa;
    LCD_WriteCmd(0x33, par, 6);       /* VSCRDEF: TFA, VSA, BFA */
    LCD_ScrollStart(0);
}

void LCD_ScrollStart(uint16_t offset)
{
    uint8_t par[2];
    uint16_t k;

    if (!s_sc_on) return;
    offset %= s_sc_len;
    s_sc_off = offset;

    /* Visual position p shows logical position c1 + (p - c1 + offset):
     * without mirroring VSP = start line + offset; with MY=1 VSP = start
     * line - offset. */
    if (s_sc_sign > 0) k = offset;
    else               k = (uint16_t)((s_sc_len - offset) % s_sc_len);

    k = (uint16_t)(s_sc_rlo + k);
    par[0] = (uint8_t)(k >> 8);
    par[1] = (uint8_t)k;
    LCD_WriteCmd(0x37, par, 2);       /* VSCSAD */
}

void LCD_ScrollOff(void)
{
    static const uint8_t full[6] = {0x00, 0x00, 0x01, 0x40, 0x00, 0x00};  /* TFA=0 VSA=320 BFA=0 */

    if (!s_sc_on) return;
    s_sc_on = 0;
    LCD_WriteCmd(0x33, full, 6);
    LCD_WriteCmd(0x37, full, 2);      /* VSP = 0: picture back to unscrolled position */
}

uint16_t LCD_ScrollMap(int16_t visual)
{
    if (!s_sc_on || visual < s_sc_c1 || visual >= s_sc_c1 + (int16_t)s_sc_len) return (uint16_t)visual;
    return (uint16_t)(s_sc_c1 + ((int16_t)(visual - s_sc_c1) + (int16_t)s_sc_off) % (int16_t)s_sc_len);
}

/* ---------------- Display control ---------------- */

void LCD_DisplayOnOff(uint8_t on)
{
    LCD_WriteCmd(on ? 0x29 : 0x28, 0, 0);
}

void LCD_Sleep(uint8_t in)
{
    if (in)
    {
        LCD_WriteCmd(0x10, 0, 0);       /* SLPIN: DC-DC / oscillator / scan stop, GRAM kept */
        delay_ms(5);                    /* datasheet: at least 5 ms before new commands */
    }
    else
    {
        LCD_WriteCmd(0x11, 0, 0);       /* SLPOUT */
        delay_ms(120);                  /* datasheet: at least 120 ms before new commands */
    }
}

void LCD_Invert(uint8_t on)
{
    LCD_WriteCmd(on ? 0x21 : 0x20, 0, 0);
}

void LCD_Idle(uint8_t on)
{
    LCD_WriteCmd(on ? 0x39 : 0x38, 0, 0);
}

/* Partial display: scan only lines c1..c2 to save power.  Scrolling is not
 * available in partial mode; leave it with LCD_PartialOff(). */
void LCD_SetPartialArea(int16_t c1, int16_t c2)
{
    uint8_t par[4];

    if (c1 < 0) c1 = 0;
    if (c2 >= (int16_t)LCD_H) c2 = (int16_t)LCD_H - 1;
    if (c2 <= c1)                     /* datasheet: start line must be below end line */
    {
        LCD_PartialOff();
        return;
    }

    par[0] = (uint8_t)(c1 >> 8);  par[1] = (uint8_t)c1;   /* PSL start line */
    par[2] = (uint8_t)(c2 >> 8);  par[3] = (uint8_t)c2;   /* PEL end line */
    LCD_WriteCmd(0x30, par, 4);       /* PTLAR */
    LCD_WriteCmd(0x12, 0, 0);         /* PTLON */
}

void LCD_PartialOff(void)
{
    LCD_WriteCmd(0x13, 0, 0);         /* NORON */
}
