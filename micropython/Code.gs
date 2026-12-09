/**
 * @OnlyCurrentDoc
 * Limits this script to the one spreadsheet it's attached to (scope: spreadsheets.currentonly)
 * instead of all of your Google Sheets.
 */

// Code.gs - Google Apps Script receiver for the sourdough gas logger
//
// Must be created from inside the Sheet (Extensions > Apps Script) - a standalone script at
// script.google.com has no "current" spreadsheet and would need the all-sheets permission.
//
// Setup:
//  1. Create a Google Sheet. Extensions > Apps Script. Paste this file in, save.
//  2. Change TOKEN below (and SHEETS_TOKEN in config.py to match).
//  3. Deploy > New deployment > type "Web app"
//       Execute as: Me      Who has access: Anyone
//  4. Copy the web-app URL (ends in /exec) into SHEETS_URL in config.py.
//  After editing this script, use Deploy > Manage deployments > Edit > New version (URL stays the same).

const TOKEN = 'change-me';
const SHEET_NAME = 'log';
const VERSION = 3;   // bump when you redeploy, so replies show which version answered

function doPost(e) {
  try {
    const raw = e.postData ? e.postData.contents : '';
    const body = JSON.parse(raw);
    // Shows up under Executions in the Apps Script editor
    console.log('v' + VERSION + ' got ' + raw.length + ' bytes, ' +
                (body.rows ? body.rows.length : 0) + ' rows, token ' +
                (typeof body.token) + ' len ' + (body.token ? body.token.length : 0));
    if (body.token !== TOKEN) {
      return reply_('bad token (v' + VERSION + ': got ' + raw.length + ' bytes, token ' +
                    (typeof body.token) + ' len ' + (body.token ? String(body.token).length : 0) +
                    ', expected len ' + TOKEN.length + ')');
    }

    const ss = SpreadsheetApp.getActiveSpreadsheet();
    let sh = ss.getSheetByName(SHEET_NAME);
    if (!sh) sh = ss.insertSheet(SHEET_NAME);

    const header = ['received'].concat(body.header);
    if (sh.getLastRow() === 0) {
      sh.appendRow(header);
      sh.setFrozenRows(1);
    }

    // Skip rows we already have (a retry after a lost reply would otherwise duplicate them).
    // Rows are keyed by device time + uptime, checked against the last 500 rows.
    const last = sh.getLastRow();
    const seen = {};
    if (last > 1) {
      const n = Math.min(500, last - 1);
      sh.getRange(last - n + 1, 2, n, 2).getValues().forEach(function (v) {
        seen[new Date(v[0]).getTime() + '|' + v[1]] = true;
      });
    }

    const now = new Date();
    const rows = [];
    body.rows.forEach(function (r) {
      // r[0] is device UTC time (ISO) or "" if the board never got NTP; fall back to receive time
      const t = r[0] ? new Date(r[0]) : now;
      if (r[0] && seen[t.getTime() + '|' + r[1]]) return;
      rows.push([now, t].concat(r.slice(1)));
    });
    if (rows.length) {
      sh.getRange(sh.getLastRow() + 1, 1, rows.length, header.length).setValues(rows);
    }
    return reply_('ok ' + rows.length + ' (v' + VERSION + ')');
  } catch (err) {
    console.error(err);
    return reply_('error ' + err);
  }
}

function doGet() {
  return reply_('sourdough logger alive (v' + VERSION + ')');
}

function reply_(msg) {
  return ContentService.createTextOutput(msg).setMimeType(ContentService.MimeType.TEXT);
}
