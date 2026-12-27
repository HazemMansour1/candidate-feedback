/** @OnlyCurrentDoc */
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
