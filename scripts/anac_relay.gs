/**
 * ANAC relay for the Flight Area Planner's data site (Google Apps Script web app).
 *
 * ANAC's server refuses GitHub's runners, so the data repo's daily workflow asks this web app, which fetches ANAC's
 * UAS zones file from Google's servers and returns it unchanged. It takes no parameters and fetches only that one
 * fixed address, so it cannot be used to reach anything else.
 *
 * Deploy: script.google.com → New project → paste this file → Deploy → New deployment → Web app,
 * "Execute as: Me", "Who has access: Anyone". The web app URL goes in the data repo's secret ANAC_RELAY_URL.
 */
const ANAC_URL = 'https://dnt.anac.pt/index.php?action=download-json';

function doGet() {
  const r = UrlFetchApp.fetch(ANAC_URL, {
    muteHttpExceptions: true,
    followRedirects: true,
    headers: { 'User-Agent': 'flight-area-planner-build' },
  });
  const text = r.getResponseCode() === 200 ? r.getContentText('UTF-8') : '';
  let ok = false;
  try {
    const d = JSON.parse(text);
    ok = Array.isArray(d.features) && d.features.length > 0;
  } catch (e) {
    ok = false;
  }
  const out = ok ? text : JSON.stringify({ error: 'ANAC answered ' + r.getResponseCode() });
  return ContentService.createTextOutput(out).setMimeType(ContentService.MimeType.JSON);
}
