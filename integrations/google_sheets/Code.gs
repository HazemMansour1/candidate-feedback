/** @OnlyCurrentDoc */
function handleDecisionEdit(e) {
  const event = rejectionEvent_(e);
  if (!event) return;
  const config = PropertiesService.getScriptProperties();
  const url = config.getProperty('WEBHOOK_URL');
  const token = config.getProperty('WEBHOOK_TOKEN');
  if (!token || !/^https:\/\/[a-z0-9-]+\.trycloudflare\.com\/webhooks\/rejection$/.test(url)) {
    throw new Error('Configure WEBHOOK_URL and WEBHOOK_TOKEN in Script Properties.');
  }
  const response = UrlFetchApp.fetch(url, {
    method: 'post',
    contentType: 'application/json',
    headers: {Authorization: 'Bearer ' + token},
    payload: JSON.stringify(event),
    followRedirects: false,
    muteHttpExceptions: true
  });
  if (response.getResponseCode() !== 202) {
    e.source.toast('Check the feedback service before retrying.', 'Candidate Feedback', 8);
    throw new Error('Webhook returned HTTP ' + response.getResponseCode());
  }
  e.source.toast('Feedback request queued: ' + event.application_id, 'Candidate Feedback', 8);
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
