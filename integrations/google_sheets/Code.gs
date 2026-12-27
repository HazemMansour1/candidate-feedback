/** @OnlyCurrentDoc */
const TEMPLATE_ID = '1Ad-xTmuhgAOqgmBgk7bYp2d2LihW7paqYV-Bxe-Kuek';

function onOpen() {
  SpreadsheetApp.getUi().createMenu('Candidate Feedback')
    .addItem('Activate Automation', 'activateAutomation')
    .addItem('Check Connection', 'checkConnection')
    .addItem('Disable Automation', 'disableAutomation')
    .addToUi();
}

function editTriggers_() {
  return ScriptApp.getProjectTriggers().filter(t =>
    t.getHandlerFunction() === 'handleDecisionEdit' &&
    t.getEventType() === ScriptApp.EventType.ON_EDIT);
}

function activateAutomation() {
  const book = SpreadsheetApp.getActive();
  const ui = SpreadsheetApp.getUi();
  if (book.getId() === TEMPLATE_ID) return ui.alert('Make a private copy first.');
  const sheet = book.getSheetByName('Applications');
  const props = PropertiesService.getScriptProperties();
  const lock = LockService.getDocumentLock();
  lock.waitLock(10000);
  let key;
  try {
    if (!props.getProperty('WEBHOOK_TOKEN') && sheet.getRange('K1').getValue() === 'CF1:inactive') {
      key = (Utilities.getUuid() + Utilities.getUuid()).replace(/-/g, '');
      if (!editTriggers_().length) {
        ScriptApp.newTrigger('handleDecisionEdit').forSpreadsheet(book).onEdit().create();
      }
      props.setProperty('WEBHOOK_TOKEN', key);
      sheet.getRange('J1:K1').setValues([['Candidate Feedback offline',
        'CF1:' + sign_('pair:' + book.getId(), key)]]);
      SpreadsheetApp.flush();
    }
  } finally {
    lock.releaseLock();
  }
  if (!key) return ui.alert('Already configured. To replace a lost key, disable and reactivate.');
  const html = HtmlService.createHtmlOutput(
    '<p>Copy this private key into the setup terminal. It is shown only once.</p>' +
    '<input readonly style="width:98%" onclick="this.select()" value="' + key + '">' +
    '<p>Keep this copy private. Never share the key.</p>');
  ui.showModalDialog(html.setWidth(460).setHeight(165), 'Pair Candidate Feedback');
}

function checkConnection() {
  const sheet = SpreadsheetApp.getActive().getSheetByName('Applications');
  const token = PropertiesService.getScriptProperties().getProperty('WEBHOOK_TOKEN');
  let status = 'Activate Automation first.';
  if (token && editTriggers_().length) {
    status = 'Offline. Run uv run candidate-feedback start.';
    try {
      const url = feedbackUrl_(sheet.getRange('J1').getValue(), token);
      const response = UrlFetchApp.fetch(url.replace('/webhooks/rejection', '/health'),
        {followRedirects: false, muteHttpExceptions: true});
      if (response.getResponseCode() === 200 && JSON.parse(response.getContentText()).instance) {
        status = 'Connected. The edit trigger is active.';
      }
    } catch (error) {
      // Do not display private connection details.
    }
  }
  SpreadsheetApp.getUi().alert(status);
}

function disableAutomation() {
  const book = SpreadsheetApp.getActive();
  const ui = SpreadsheetApp.getUi();
  if (book.getId() === TEMPLATE_ID) return ui.alert('Make a private copy first.');
  if (ui.alert('Disable automation and revoke this key?', ui.ButtonSet.YES_NO) !== ui.Button.YES) return;
  editTriggers_().forEach(t => ScriptApp.deleteTrigger(t));
  PropertiesService.getScriptProperties().deleteProperty('WEBHOOK_TOKEN');
  book.getSheetByName('Applications').getRange('J1:K1').setValues([['', 'CF1:inactive']]);
  ui.alert('Disabled. Stop the CLI if it is running.');
}

function handleDecisionEdit(e) {
  const event = rejectionEvent_(e);
  if (!event) return;
  const token = PropertiesService.getScriptProperties().getProperty('WEBHOOK_TOKEN');
  const address = e.range.getSheet().getRange('J1').getValue();
  const url = feedbackUrl_(address, token);
  const body = JSON.stringify(event);
  const timestamp = String(Math.floor(Date.now() / 1000));
  const signature = sign_('event:' + timestamp + ':' + body, token);
  const response = UrlFetchApp.fetch(url, {
    method: 'post',
    contentType: 'application/json',
    headers: {Authorization: 'Feedback ' + timestamp + '.' + signature},
    payload: body,
    followRedirects: false,
    muteHttpExceptions: true
  });
  if (response.getResponseCode() !== 202) {
    e.source.toast('Check the feedback service before retrying.', 'Candidate Feedback', 8);
    throw new Error('Webhook returned HTTP ' + response.getResponseCode());
  }
  e.source.toast('Feedback request queued: ' + event.application_id, 'Candidate Feedback', 8);
}

function sign_(message, token) {
  return Utilities.base64Encode(Utilities.computeHmacSha256Signature(message, token));
}

function feedbackUrl_(address, token) {
  const [url, signature] = String(address).split('|');
  if (!token || !/^https:\/\/[a-z0-9-]+\.trycloudflare\.com\/webhooks\/rejection$/.test(url) ||
      sign_('tunnel:' + url, token) !== signature) {
    throw new Error('Start Candidate Feedback and check the shared WEBHOOK_TOKEN.');
  }
  return url;
}

function rejectionEvent_(e) {
  if (!e || !e.range || e.value !== 'Rejected' || e.oldValue === 'Rejected') return null;
  const cell = e.range;
  if (cell.getNumRows() !== 1 || cell.getNumColumns() !== 1 || cell.getRow() < 2 || cell.getColumn() !== 5) return null;
  const sheet = cell.getSheet();
  if (sheet.getName() !== 'Applications' || cell.getValue() !== 'Rejected') return null;
  const id = sheet.getRange(cell.getRow(), 1).getDisplayValue().trim();
  if (!id) return null;
  return {application_id: id, previous_decision: e.oldValue || null, decision: 'Rejected'};
}
