// The LINE bot's account. Every server has a bot of its own: the laptop's is 關懷機器人 @856uanbz since 18 Dec 2026; a web
// app built for another server is told (VITE_LINE_BOT, set in .github/workflows/deploy.yml for the shared one). A new bot
// means that one value and its QR picture in public/. (`?.`: the unit tests run without Vite.)
const LINE_BOT = import.meta.env?.VITE_LINE_BOT || '856uanbz';

// The QR code that adds the bot as a friend. A new bot gets a new file name: Cloudflare and browsers keep serving an
// old picture under the same name.
export const LINE_BOT_QR = `/line-bot-qr-${LINE_BOT}.png`;

/** The address inside that QR code, for a phone that cannot scan its own screen. */
export const LINE_BOT_LINK = `https://line.me/R/ti/p/%40${LINE_BOT}`;
