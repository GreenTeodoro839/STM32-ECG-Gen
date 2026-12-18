#include "lcd.h"
#include "lcdfont.h"
#include <stdarg.h>

/*==============================================================================
 * ST7789 drawing layer.  All coordinates are logical; clipping is done by
 * LCD_FillRect / LCD_Address_Set.  Writing to the panel is dominated by
 * setting the window (11 bytes, 6 SPI transfers) and per-call SPI overhead,
 * so contiguous pixels are merged into one window and sent in one block
 * rather than point by point through HAL.
 *
 * Ported from ECG-IoT User/Drv/LCD/lcd.c (GCC).
 * Changes for ECG-Gen (ARMCC 5):
 *   - Comments translated to English and re-indented to 4 spaces.
 *   - External font dependency removed: no lcd_font_store.h include, no
 *     UTF-8 / GBK decoder and no LCD_ShowGBK / LCD_ShowChinese* wrappers
 *     (the W25Q128 font flash does not exist on this board).  Text is the
 *     built-in ASCII set of lcdfont.c: LCD_ShowChar / LCD_ShowString /
 *     LCD_StringWidth are ASCII-only now.
 *   - Everything else (shapes, bitmaps, integer/float helpers, mini printf,
 *     picture blit) is unchanged.
 *============================================================================*/

#define LCD_SWAP(a, b)  do { int16_t t_ = (a); (a) = (b); (b) = t_; } while (0)

/* ---------------- Basic graphics ---------------- */

void LCD_FillRect(int16_t x1, int16_t y1, int16_t x2, int16_t y2, uint16_t color)
{
    uint32_t n;

    if (x1 < 0) x1 = 0;
    if (y1 < 0) y1 = 0;
    if (x2 > (int16_t)LCD_W - 1) x2 = LCD_W - 1;
    if (y2 > (int16_t)LCD_H - 1) y2 = LCD_H - 1;
    if (x1 > x2 || y1 > y2) return;          /* entirely off screen */

    n = (uint32_t)(uint16_t)(x2 - x1 + 1) * (uint32_t)(uint16_t)(y2 - y1 + 1);
    if (LCD_Address_Set((uint16_t)x1, (uint16_t)y1, (uint16_t)x2, (uint16_t)y2))
    {
        LCD_WriteColor(color, n);
    }
}

void LCD_Fill(uint16_t xsta, uint16_t ysta, uint16_t xend, uint16_t yend, uint16_t color)
{
    /* Example convention: half-open.  xend/yend is the first pixel not drawn. */
    if (xend > xsta && yend > ysta)
    {
        LCD_FillRect((int16_t)xsta, (int16_t)ysta, (int16_t)(xend - 1u), (int16_t)(yend - 1u), color);
    }
}

void LCD_Clear(uint16_t color)
{
    LCD_FillRect(0, 0, (int16_t)LCD_W - 1, (int16_t)LCD_H - 1, color);
}

void LCD_DrawPoint(int16_t x, int16_t y, uint16_t color)
{
    if ((uint16_t)x >= LCD_W || (uint16_t)y >= LCD_H) return;   /* negatives also read >= size as uint16_t */
    LCD_Address_Set((uint16_t)x, (uint16_t)y, (uint16_t)x, (uint16_t)y);
    LCD_WR_DATA(color);
}

void LCD_DrawHLine(int16_t x1, int16_t x2, int16_t y, uint16_t color)
{
    if (x1 > x2) LCD_SWAP(x1, x2);
    LCD_FillRect(x1, y, x2, y, color);
}

void LCD_DrawVLine(int16_t x, int16_t y1, int16_t y2, uint16_t color)
{
    if (y1 > y2) LCD_SWAP(y1, y2);
    LCD_FillRect(x, y1, x, y2, color);
}

void LCD_DrawLine(int16_t x1, int16_t y1, int16_t x2, int16_t y2, uint16_t color)
{
    int16_t dx, dy, sx, sy, err, x, y, run0;

    if (x1 > x2)                        /* normalise to left to right */
    {
        LCD_SWAP(x1, x2);
        LCD_SWAP(y1, y2);
    }
    dx = (int16_t)(x2 - x1);            /* dx >= 0 */
    dy = (int16_t)(y2 - y1);
    if (dy == 0) { LCD_DrawHLine(x1, x2, y1, color); return; }
    if (dx == 0) { LCD_DrawVLine(x1, y1, y2, color); return; }

    sy = (dy > 0) ? 1 : -1;             /* y step direction (shallow lines) */
    if (dy < 0) dy = (int16_t)-dy;

    if (dx >= dy)
    {
        /* Shallow line: advance per column; consecutive pixels on one row
         * are merged into one window. */
        err = (int16_t)(dx / 2);
        run0 = x1;
        y = y1;
        for (x = (int16_t)(x1 + 1); x <= (int16_t)(x2 + 1); x++)
        {
            uint8_t step = 1;               /* last round (x == x2+1) always flushes */
            if (x <= x2)
            {
                err = (int16_t)(err - dy);
                step = (err < 0) ? 1u : 0u;
                if (err < 0) err = (int16_t)(err + dx);
            }
            if (step)
            {
                LCD_FillRect(run0, y, (int16_t)(x - 1), y, color);
                y = (int16_t)(y + sy);
                run0 = x;
            }
        }
    }
    else
    {
        /* Steep line: walk top to bottom per row; consecutive pixels in one
         * column are merged into one window. */
        if (y1 > y2)
        {
            LCD_SWAP(y1, y2);
            LCD_SWAP(x1, x2);
        }
        sx = (x2 >= x1) ? 1 : -1;
        err = (int16_t)(dy / 2);
        run0 = y1;
        x = x1;
        for (y = (int16_t)(y1 + 1); y <= (int16_t)(y2 + 1); y++)
        {
            uint8_t step = 1;               /* last round (y == y2+1) always flushes */
            if (y <= y2)
            {
                err = (int16_t)(err - dx);
                step = (err < 0) ? 1u : 0u;
                if (err < 0) err = (int16_t)(err + dy);
            }
            if (step)
            {
                LCD_FillRect(x, run0, x, (int16_t)(y - 1), color);
                x = (int16_t)(x + sx);
                run0 = y;
            }
        }
    }
}

void LCD_DrawRectangle(int16_t x1, int16_t y1, int16_t x2, int16_t y2, uint16_t color)
{
    if (x1 > x2) LCD_SWAP(x1, x2);
    if (y1 > y2) LCD_SWAP(y1, y2);
    LCD_DrawHLine(x1, x2, y1, color);
    LCD_DrawHLine(x1, x2, y2, color);
    LCD_DrawVLine(x1, y1, y2, color);
    LCD_DrawVLine(x2, y1, y2, color);
}

void LCD_FillRectangle(int16_t x1, int16_t y1, int16_t x2, int16_t y2, uint16_t color)
{
    LCD_FillRect(x1, y1, x2, y2, color);
}

void LCD_DrawCircle(int16_t x0, int16_t y0, int16_t r, uint16_t color)
{
    int16_t f, ddF_x, ddF_y, x, y;

    if (r < 0) r = (int16_t)-r;
    if (r == 0) { LCD_DrawPoint(x0, y0, color); return; }

    /* Midpoint circle algorithm */
    f = (int16_t)(1 - r);
    ddF_x = 1;
    ddF_y = (int16_t)(-2 * r);
    x = 0;
    y = r;
    LCD_DrawPoint(x0, (int16_t)(y0 + y), color);
    LCD_DrawPoint(x0, (int16_t)(y0 - y), color);
    LCD_DrawPoint((int16_t)(x0 + y), y0, color);
    LCD_DrawPoint((int16_t)(x0 - y), y0, color);
    while (x < y)
    {
        if (f >= 0)
        {
            y--;
            ddF_y = (int16_t)(ddF_y + 2);
            f = (int16_t)(f + ddF_y);
        }
        x++;
        ddF_x = (int16_t)(ddF_x + 2);
        f = (int16_t)(f + ddF_x);
        LCD_DrawPoint((int16_t)(x0 + x), (int16_t)(y0 + y), color);
        LCD_DrawPoint((int16_t)(x0 - x), (int16_t)(y0 + y), color);
        LCD_DrawPoint((int16_t)(x0 + x), (int16_t)(y0 - y), color);
        LCD_DrawPoint((int16_t)(x0 - x), (int16_t)(y0 - y), color);
        LCD_DrawPoint((int16_t)(x0 + y), (int16_t)(y0 + x), color);
        LCD_DrawPoint((int16_t)(x0 - y), (int16_t)(y0 + x), color);
        LCD_DrawPoint((int16_t)(x0 + y), (int16_t)(y0 - x), color);
        LCD_DrawPoint((int16_t)(x0 - y), (int16_t)(y0 - x), color);
    }
}

void Draw_Circle(int16_t x0, int16_t y0, int16_t r, uint16_t color)
{
    LCD_DrawCircle(x0, y0, r, color);
}

void LCD_FillCircle(int16_t x0, int16_t y0, int16_t r, uint16_t color)
{
    int32_t rr;
    int16_t dy, w;

    if (r < 0) r = (int16_t)-r;
    if (r == 0) { LCD_DrawPoint(x0, y0, color); return; }

    /* Half width w per row from the centre outwards (monotonic, so w only
     * decreases in the while loop). */
    rr = (int32_t)r * r;
    w = r;
    for (dy = 0; dy <= r; dy++)
    {
        while (w > 0 && (int32_t)w * w + (int32_t)dy * dy > rr) w--;
        LCD_FillRect((int16_t)(x0 - w), (int16_t)(y0 + dy), (int16_t)(x0 + w), (int16_t)(y0 + dy), color);
        if (dy != 0)
            LCD_FillRect((int16_t)(x0 - w), (int16_t)(y0 - dy), (int16_t)(x0 + w), (int16_t)(y0 - dy), color);
    }
}

/* ---------------- Monochrome bitmaps ---------------- */

/* Bit (row, col) of a bitmap row-major, w/8 bytes per row, bit0 leftmost. */
static uint8_t mono_bit(const uint8_t *bits, uint8_t bpr, int16_t row, int16_t col)
{
    return (uint8_t)((bits[(uint16_t)row * bpr + (uint16_t)(col >> 3)] >> (col & 7)) & 1u);
}

void LCD_DrawBitmap(int16_t x, int16_t y, uint8_t w, uint8_t h, const uint8_t *bits,
                    uint16_t fc, uint16_t bc, uint8_t mode)
{
    static uint16_t line[LCD_W];        /* one row of pixels (opaque mode) */
    int16_t cx1, cy1, cx2, cy2, r, c, run0;
    uint8_t bpr = (uint8_t)(w >> 3);
    uint8_t whole;

    if (w == 0u || h == 0u || (w & 7u) != 0u || bpr == 0u) return;   /* width must be a multiple of 8 */

    /* Clip */
    cx1 = (x > 0) ? x : 0;
    cy1 = (y > 0) ? y : 0;
    cx2 = (int16_t)(x + w - 1);
    cy2 = (int16_t)(y + h - 1);
    if (cx2 > (int16_t)LCD_W - 1) cx2 = LCD_W - 1;
    if (cy2 > (int16_t)LCD_H - 1) cy2 = LCD_H - 1;
    if (cx1 > cx2 || cy1 > cy2) return;

    if (mode != LCD_MODE_OPAQUE)
    {
        /* Transparent mode: background pixels must stay untouched (GRAM
         * cannot be written sparsely), so each run of foreground pixels in a
         * row becomes one window. */
        for (r = cy1; r <= cy2; r++)
        {
            c = cx1;
            while (c <= cx2)
            {
                while (c <= cx2 && !mono_bit(bits, bpr, (int16_t)(r - y), (int16_t)(c - x))) c++;
                if (c > cx2) break;
                run0 = c;
                while (c <= cx2 && mono_bit(bits, bpr, (int16_t)(r - y), (int16_t)(c - x))) c++;
                LCD_FillRect(run0, r, (int16_t)(c - 1), r, fc);
            }
        }
        return;
    }

    /* Opaque mode: when the whole glyph is on screen set the window once and
     * stream pixels row by row; the address pointer advances by itself. */
    whole = (uint8_t)((cx1 == x) && (cy1 == y) && (cx2 == (int16_t)(x + w - 1)) && (cy2 == (int16_t)(y + h - 1)));
    if (whole) (void)LCD_Address_Set((uint16_t)cx1, (uint16_t)cy1, (uint16_t)cx2, (uint16_t)cy2);
    for (r = cy1; r <= cy2; r++)
    {
        for (c = cx1; c <= cx2; c++)
        {
            line[c - cx1] = mono_bit(bits, bpr, (int16_t)(r - y), (int16_t)(c - x)) ? fc : bc;
        }
        if (!whole) (void)LCD_Address_Set((uint16_t)cx1, (uint16_t)r, (uint16_t)cx2, (uint16_t)r);
        LCD_WritePixels(line, (uint32_t)(uint16_t)(cx2 - cx1 + 1));
    }
}

/* ---------------- Text ---------------- */

void LCD_ShowChar(int16_t x, int16_t y, char ch, uint16_t fc, uint16_t bc, uint8_t sizey, uint8_t mode)
{
    uint8_t c = (uint8_t)ch;
    const uint8_t *bits;

    if (sizey == 24U) {
        /* 24-dot line: use the built-in 8x16 centred with 2 px padding on
         * each side, keeping half width. */
        if (mode == LCD_MODE_OPAQUE) LCD_FillRect(x, y, x + 11, y + 23, bc);
        x += 2;
        y += 4;
        sizey = LCD_FONT_8x16;
    }
    if (sizey != LCD_FONT_8x16 && sizey != LCD_FONT_16x32) return;
    if (c < LCD_ASCII_FIRST || c >= LCD_ASCII_FIRST + LCD_ASCII_COUNT) return;

    c = (uint8_t)(c - LCD_ASCII_FIRST);
    bits = (sizey == LCD_FONT_8x16) ? &ascii_1608[c][0] : &ascii_3216[c][0];
    /* Bytes per row = width/8 = sizey/16: 1 for 8x16, 2 for 16x32. */
    LCD_DrawBitmap(x, y, (uint8_t)(sizey >> 1), sizey, bits, fc, bc, mode);
}

int16_t LCD_ShowString(int16_t x, int16_t y, const char *p, uint16_t fc, uint16_t bc, uint8_t sizey, uint8_t mode)
{
    uint8_t w = LCD_FONT_W(sizey);

    while (*p && x < LCD_W)
    {
        LCD_ShowChar(x, y, *p, fc, bc, sizey, mode);
        x = (int16_t)(x + w);
        p++;
    }
    return x;
}

uint16_t LCD_StringWidth(const char *p, uint8_t sizey)
{
    uint16_t width = 0;

    while (*p) { width = (uint16_t)(width + LCD_FONT_W(sizey)); p++; }
    return width;
}

/* 10 to the power n (n <= 9) */
static uint32_t lcd_pow10(uint8_t n)
{
    uint32_t v = 1u;

    while (n--) v *= 10u;
    return v;
}

void LCD_ShowIntNum(int16_t x, int16_t y, int32_t num, uint8_t len, uint16_t fc, uint16_t bc, uint8_t sizey)
{
    char s[11];                         /* len is at most 10 */
    uint32_t v;
    uint8_t neg = 0u, i, limit;

    if (len == 0u || len > 10u) return;

    if (num < 0)
    {
        neg = 1u;
        v = (uint32_t)(-(num + 1)) + 1u;  /* avoid overflow on -2147483648 */
    }
    else v = (uint32_t)num;

    limit = (uint8_t)(len - neg);       /* digit cells (minus sign excluded) */
    if (v >= lcd_pow10(limit))
    {
        /* Does not fit: show len '-' rather than silently truncating. */
        for (i = 0u; i < len; i++) s[i] = '-';
        s[len] = '\0';
    }
    else
    {
        for (i = 0u; i < len; i++) s[i] = ' ';
        i = len;
        do
        {
            s[--i] = (char)('0' + v % 10u);  /* fill from the lowest digit */
            v /= 10u;
        } while (v != 0u && i > neg);
        if (neg) s[i - 1u] = '-';
        s[len] = '\0';
    }
    (void)LCD_ShowString(x, y, s, fc, bc, sizey, LCD_MODE_OPAQUE);
}

void LCD_ShowFloatNum(int16_t x, int16_t y, float num, uint8_t int_len, uint8_t dec_len,
                      uint16_t fc, uint16_t bc, uint8_t sizey)
{
    char s[21];                         /* 9 integer digits + '.' + 6 decimals + margin */
    float a;
    uint32_t ip, fp, scale;
    uint8_t neg = 0u, total, i, n;

    if (int_len == 0u || int_len > 9u || dec_len > 6u) return;
    total = (uint8_t)(int_len + (dec_len ? dec_len + 1u : 0u));

    if (num < 0.0f) { neg = 1u; a = -num; }
    else a = num;

    /* Round to dec_len decimals; a carry may add one to the integer part. */
    scale = lcd_pow10(dec_len);
    ip = (uint32_t)a;
    a = a - (float)ip;
    fp = (uint32_t)(a * (float)scale + 0.5f);
    if (fp >= scale) { fp = 0u; ip++; }

    if (ip >= lcd_pow10((uint8_t)(int_len - neg)))
    {
        for (i = 0u; i < total; i++) s[i] = '-';
        s[total] = '\0';
    }
    else
    {
        n = 0;
        if (neg) s[n++] = '-';
        /* Integer part in fixed width, zero padded. */
        for (i = (uint8_t)(int_len - neg); i > 0u; i--)
        {
            s[n++] = (char)('0' + (ip / lcd_pow10((uint8_t)(i - 1u)) % 10u));
        }
        if (dec_len)
        {
            s[n++] = '.';
            for (i = dec_len; i > 0u; i--)
            {
                s[n++] = (char)('0' + (fp / lcd_pow10((uint8_t)(i - 1u)) % 10u));
            }
        }
        s[n] = '\0';
    }
    (void)LCD_ShowString(x, y, s, fc, bc, sizey, LCD_MODE_OPAQUE);
}

void LCD_ShowFloatNum1(int16_t x, int16_t y, float num, uint8_t len, uint16_t fc, uint16_t bc, uint8_t sizey)
{
    if (len < 3u) return;
    LCD_ShowFloatNum(x, y, num, (uint8_t)(len - 2u), 2u, fc, bc, sizey);
}

/* ---------- Mini formatter: only integers / characters / strings, does not pull in newlib printf ---------- */

#define F_LEFT    0x01u
#define F_ZERO    0x02u
#define F_PLUS    0x04u
#define F_SPACE   0x08u

#define PUT(ch)  do { if (o < end) *o++ = (char)(ch); } while (0)

/* Emit one converted integer: v is the absolute value. */
static void fmt_int(char **po, char *end, uint32_t v, uint8_t base, uint8_t upper,
                    uint8_t neg, uint8_t flags, int16_t width, int16_t prec)
{
    char d[32];
    const char *hex = upper ? "0123456789ABCDEF" : "0123456789abcdef";
    char *o = *po;
    char sign = 0, pc;
    uint8_t nd = 0u, i;
    int16_t pad;

    if (neg) sign = '-';
    else if (flags & F_PLUS) sign = '+';
    else if (flags & F_SPACE) sign = ' ';

    if (!(v == 0u && prec == 0))
    {
        do { d[nd++] = hex[v % base]; v /= base; } while (v != 0u && nd < sizeof(d));
    }
    while (nd < sizeof(d) && nd < prec) d[nd++] = '0';      /* precision = minimum digits */
    pad = (int16_t)(width - nd - (sign ? 1 : 0));           /* remaining padding */

    if (!(flags & F_LEFT))
    {
        pc = ((flags & F_ZERO) && prec < 0) ? '0' : ' ';      /* no zero padding with explicit precision */
        if (pc == ' ') { while (pad > 0) { PUT(' '); pad--; } }
        if (sign) PUT(sign);
        if (pc == '0') { while (pad > 0) { PUT('0'); pad--; } }
    }
    else if (sign) PUT(sign);

    for (i = nd; i > 0u; i--) PUT(d[i - 1u]);

    if (flags & F_LEFT) { while (pad > 0) { PUT(' '); pad--; } }
    *po = o;
}

static void lcd_vformat(char *buf, uint16_t n, const char *fmt, va_list ap)
{
    char *o = buf, *end = buf + n - 1;
    uint8_t flags;
    int16_t width, prec;

    while (*fmt != '\0')
    {
        if (*fmt != '%') { PUT(*fmt++); continue; }
        fmt++;                                              /* skip '%' */
        if (*fmt == '%') { PUT('%'); fmt++; continue; }

        flags = 0u;
        for (;;)
        {
            if (*fmt == '-') flags |= F_LEFT;
            else if (*fmt == '0') flags |= F_ZERO;
            else if (*fmt == '+') flags |= F_PLUS;
            else if (*fmt == ' ') flags |= F_SPACE;
            else break;
            fmt++;
        }
        width = 0;
        if (*fmt == '*')
        {
            width = (int16_t)va_arg(ap, int);
            if (width < 0) { flags |= F_LEFT; width = (int16_t)-width; }
            fmt++;
        }
        else while (*fmt >= '0' && *fmt <= '9') { width = (int16_t)(width * 10 + (*fmt - '0')); fmt++; }

        prec = -1;                                          /* -1 = no precision given */
        if (*fmt == '.')
        {
            fmt++;
            prec = 0;
            if (*fmt == '*') { prec = (int16_t)va_arg(ap, int); fmt++; }
            else while (*fmt >= '0' && *fmt <= '9') { prec = (int16_t)(prec * 10 + (*fmt - '0')); fmt++; }
            if (prec < 0) prec = -1;
        }
        while (*fmt == 'l' || *fmt == 'h') fmt++;           /* l / h prefixes: int and long are 32 bit here */

        if (*fmt == 'd' || *fmt == 'i')
        {
            int32_t v = (int32_t)va_arg(ap, int32_t);
            if (v < 0) fmt_int(&o, end, (uint32_t)(-(v + 1)) + 1u, 10u, 0u, 1u, flags, width, prec);
            else fmt_int(&o, end, (uint32_t)v, 10u, 0u, 0u, flags, width, prec);
        }
        else if (*fmt == 'u')
        {
            fmt_int(&o, end, (uint32_t)va_arg(ap, uint32_t), 10u, 0u, 0u, flags, width, prec);
        }
        else if (*fmt == 'x' || *fmt == 'X')
        {
            fmt_int(&o, end, (uint32_t)va_arg(ap, uint32_t), 16u, (uint8_t)(*fmt == 'X'), 0u, flags, width, prec);
        }
        else if (*fmt == 'c')
        {
            char ch = (char)va_arg(ap, int);
            int16_t k;

            for (k = (int16_t)(width - 1); k > 0 && !(flags & F_LEFT); k--) PUT(' ');
            PUT(ch);
            for (k = (int16_t)(width - 1); k > 0 && (flags & F_LEFT); k--) PUT(' ');
        }
        else if (*fmt == 's')
        {
            const char *s = va_arg(ap, const char *);
            int16_t len = 0, k;
            if (s == 0) s = "(null)";
            while (s[len] != '\0' && (prec < 0 || len < prec)) len++;
            if (!(flags & F_LEFT)) { for (k = (int16_t)(width - len); k > 0; k--) PUT(' '); }
            for (k = 0; k < len; k++) PUT(s[k]);
            if (flags & F_LEFT) { for (k = (int16_t)(width - len); k > 0; k--) PUT(' '); }
        }
        else
        {
            /* Unknown conversions (including %f) are printed as-is. */
            PUT('%');
            if (*fmt != '\0') PUT(*fmt);
        }
        if (*fmt != '\0') fmt++;
    }
    *o = '\0';
}

void LCD_Printf(int16_t x, int16_t y, uint16_t fc, uint16_t bc, uint8_t sizey, const char *fmt, ...)
{
    char buf[LCD_PRINTF_MAX];
    va_list ap;

    va_start(ap, fmt);
    lcd_vformat(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    (void)LCD_ShowString(x, y, buf, fc, bc, sizey, LCD_MODE_OPAQUE);
}

/* ---------------- Pictures ---------------- */

void LCD_ShowPicture(int16_t x, int16_t y, int16_t w, int16_t h, const uint8_t *pic)
{
    int16_t cx1, cy1, cx2, cy2, vw, vh, r;

    if (w <= 0 || h <= 0 || pic == 0) return;

    cx1 = (x > 0) ? x : 0;
    cy1 = (y > 0) ? y : 0;
    cx2 = (int16_t)(x + w - 1);
    cy2 = (int16_t)(y + h - 1);
    if (cx2 > (int16_t)LCD_W - 1) cx2 = LCD_W - 1;
    if (cy2 > (int16_t)LCD_H - 1) cy2 = LCD_H - 1;
    if (cx1 > cx2 || cy1 > cy2) return;
    vw = (int16_t)(cx2 - cx1 + 1);
    vh = (int16_t)(cy2 - cy1 + 1);

    if (vw == w && vh == h)
    {
        /* Fully on screen: one window and one block transfer. */
        (void)LCD_Address_Set((uint16_t)cx1, (uint16_t)cy1, (uint16_t)cx2, (uint16_t)cy2);
        LCD_WriteBytes(pic, (uint32_t)((uint32_t)w * (uint32_t)h) * 2u);
        return;
    }

    /* Partly off screen: send only the visible segment of each row.
     * Picture data is row-major, 2 bytes per pixel. */
    for (r = 0; r < vh; r++)
    {
        (void)LCD_Address_Set((uint16_t)cx1, (uint16_t)(cy1 + r), (uint16_t)cx2, (uint16_t)(cy1 + r));
        LCD_WriteBytes(pic + ((uint32_t)(cy1 + r - y) * (uint32_t)w + (uint32_t)(cx1 - x)) * 2u,
                       (uint32_t)(uint16_t)vw * 2u);
    }
}
