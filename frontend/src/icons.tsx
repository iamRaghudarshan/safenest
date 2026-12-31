// Inline SVG icons (stroke-based, inherit currentColor). Keeps the bundle asset-free.
type P = { className?: string }
const S = (d: string) => (p: P) => (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
    strokeLinecap="round" strokeLinejoin="round" className={p.className}>
    {d.split('|').map((seg, i) => <path key={i} d={seg} />)}
  </svg>
)

export const IcHome = S('M3 10.5 12 3l9 7.5|M5 9.5V21h14V9.5')
export const IcModules = S('M4 4h6v6H4z|M14 4h6v6h-6z|M4 14h6v6H4z|M14 14h6v6h-6z')
export const IcBell = S('M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9|M13.7 21a2 2 0 0 1-3.4 0')
export const IcUser = S('M20 21a8 8 0 0 0-16 0|M12 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8z')
export const IcLoans = S('M3 7h18v12H3z|M3 11h18|M7 15h4')
export const IcCards = S('M2 5h20v14H2z|M2 10h20|M6 15h4')
export const IcShield = S('M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z')
export const IcTrend = S('M3 17l6-6 4 4 8-8|M15 7h6v6')
// A seedling — the admin Growth page.
export const IcSprout = S('M12 21v-9|M12 14.5c0-3.2-2.4-5.5-5.6-5.5H4.5v1.2c0 3 2.3 5.3 5.3 5.3H12|M12 11.5c0-3.2 2.4-5.5 5.6-5.5h1.9v1.2c0 3-2.3 5.3-5.3 5.3H12')
export const IcWallet = S('M3 7h16a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z|M3 7l0-2h13v2|M17 13h.01')
export const IcCheck = S('M9 11l3 3L22 4|M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11')
export const IcImage = S('M3 3h18v18H3z|M3 15l5-5 4 4 3-3 6 6')
export const IcLock = S('M5 11h14v10H5z|M8 11V7a4 4 0 0 1 8 0v4')
export const IcDoc = S('M6 2h8l4 4v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2z|M14 2v6h6|M8 13h8|M8 17h5')
// A grid — the spreadsheet editor.
export const IcWrite = S('M6 2h12a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2z|M8 7h8|M8 11h8|M8 15h5')
export const IcSheet = S('M4 5a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2z|M4 9h16|M4 15h16|M10 3v18')
// A lightbulb, the way Keep marks notes.
export const IcNote = S('M9 18h6|M10 22h4|M12 2a7 7 0 0 0-4 12.7c.6.5 1 1.3 1 2.1V17h6v-.2c0-.8.4-1.6 1-2.1A7 7 0 0 0 12 2z')
export const IcLogout = S('M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4|M16 17l5-5-5-5|M21 12H9')
export const IcMoon = S('M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z')
export const IcTrash = S('M4 7h16|M10 11v6|M14 11v6|M6 7l1 13h10l1-13|M9 7V4h6v3')
export const IcEdit = S('M12 20h9|M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z')
// A flame — the streak, which is what a habit tracker is really about.
export const IcHabits = S('M12 22a7 7 0 0 0 7-7c0-3-2-5.2-3.3-7-1 1.1-2.2 1.6-3.2 1.6C13.4 6.3 12.3 3.2 10 2c.6 3-.9 4.7-2.4 6.2C6.1 9.8 5 11.8 5 15a7 7 0 0 0 7 7z')

// Settings glyphs. Same 24px grid, 2px stroke and round caps as the set above,
// so a settings row looks like the side menu instead of a row of emoji.
export const IcPalette = S('M12 22a10 10 0 1 1 10-10c0 2.8-2.2 4-4 4h-2a2 2 0 0 0-1.5 3.3A1.6 1.6 0 0 1 12 22z|M7.5 10.5h.01|M12 7.5h.01|M16.5 10.5h.01')
export const IcWifi = S('M2 8.8a15 15 0 0 1 20 0|M5 12.9a10 10 0 0 1 14 0|M8.5 16.4a5 5 0 0 1 7 0|M12 20h.01')
export const IcDatabase = S('M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3z|M4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6|M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3')
export const IcTicket = S('M3 7a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v3a2 2 0 0 0 0 4v3a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-3a2 2 0 0 0 0-4z|M13 5v2|M13 11v2|M13 17v2')
export const IcKey = S('M14 10l7-7|M18 6l3 3|M15 9l2 2|M9.5 14.5a4.5 4.5 0 1 1-6.4 6.4 4.5 4.5 0 0 1 6.4-6.4z')
export const IcMail = S('M3 5h18v14H3z|M3 7l9 6 9-6')
export const IcPhone = S('M7 2h10a1 1 0 0 1 1 1v18a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1V3a1 1 0 0 1 1-1z|M11 18h2')
export const IcCloud = S('M17.5 19H8a6 6 0 1 1 5.7-7.9A4.5 4.5 0 1 1 17.5 19z')
export const IcSparkle = S('M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z|M19 16l.7 2 2 .7-2 .7-.7 2-.7-2-2-.7 2-.7z')
export const IcFolder = S('M3 6a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z')
export const IcMonitor = S('M3 4h18v12H3z|M8 20h8|M12 16v4')
export const IcClock = S('M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20z|M12 6v6l4 2')
export const IcBellOff = S('M18 8a6 6 0 0 0-9.3-5|M6 8c0 7-3 9-3 9h14|M13.7 21a2 2 0 0 1-3.4 0|M2 2l20 20')
export const IcPin = S('M12 22s7-6.2 7-12a7 7 0 0 0-14 0c0 5.8 7 12 7 12z|M12 12.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5z')
export const IcList = S('M9 6h11|M9 12h11|M9 18h11|M4 6h.01|M4 12h.01|M4 18h.01')
export const IcChart = S('M4 20V10|M10 20V4|M16 20v-7|M22 20H2')
export const IcCalendar = S('M3 5h18v16H3z|M3 10h18|M8 3v4|M16 3v4')
export const IcSave = S('M5 3h11l5 5v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z|M7 3v5h8|M7 21v-7h10v7')
export const IcDrive = S('M3 13h18v6H3z|M5 13l3-8h8l3 8|M7 16h.01')
export const IcUsers = S('M16 21a6 6 0 0 0-12 0|M10 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8z|M22 21a6 6 0 0 0-4-5.6|M16 3.1a4 4 0 0 1 0 7.8')
export const IcGlobe = S('M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20z|M2 12h20|M12 2a15 15 0 0 1 0 20 15 15 0 0 1 0-20z')
export const IcUpload = S('M12 16V4|M7 9l5-5 5 5|M4 20h16')
export const IcRefresh = S('M21 12a9 9 0 1 1-2.6-6.4L21 8|M21 3v5h-5')
export const IcAlert = S('M12 3l10 18H2z|M12 10v4|M12 17h.01')
export const IcHourglass = S('M6 2h12|M6 22h12|M7 2v3a5 5 0 0 0 10 0V2|M7 22v-3a5 5 0 0 1 10 0v3')
export const IcPulse = S('M22 12h-4l-3 8-6-16-3 8H2')
export const IcHelp = S('M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20z|M9.1 9a3 3 0 0 1 5.8 1c0 2-3 3-3 3|M12 17h.01')
export const IcHash = S('M4 9h16|M4 15h16|M10 3 8 21|M16 3l-2 18')
export const IcInfo = S('M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20z|M12 8v5|M12 16h.01')
export const IcPackage = S('M21 8l-9-5-9 5v8l9 5 9-5z|M3 8l9 5 9-5|M12 13v8')
export const IcLayers = S('M12 2 2 7l10 5 10-5z|M2 17l10 5 10-5|M2 12l10 5 10-5')
export const IcTick = S('M20 6 9 17l-5-5')
export const IcSearch = S('M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16z|M21 21l-4.3-4.3')
