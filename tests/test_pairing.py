"""Exercise setup without accessing real credentials or external services."""

import asyncio
import json
import shutil
import subprocess
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from candidate_feedback.google_workspace import mcp, operations, pairing


@pytest.fixture
def vault(monkeypatch):
    store = Mock()
    store.get_password.return_value = None
    monkeypatch.setattr(pairing, "credential_store", lambda: store)
    monkeypatch.setattr(pairing.sys, "stdin", Mock(isatty=lambda: True))
    return store


def test_pair_wizard(monkeypatch, vault, capsys):
    key = "a" * 64
    marker = "CF1:" + pairing.sign(key, b"pair:copy")
    monkeypatch.setattr(mcp, "access_token", lambda: "fake")
    monkeypatch.setattr(mcp, "connect", lambda *_: nullcontext(None))
    monkeypatch.setattr(mcp, "list_tools", AsyncMock(return_value={"create_draft", "get_draft"}))
    read = AsyncMock(side_effect=[[operations.HEADERS], [["CF1:inactive"]], [[marker]]])
    monkeypatch.setattr(operations, "_read_values", read)
    monkeypatch.setattr("builtins.input", lambda _: "")
    monkeypatch.setattr(pairing, "getpass", Mock(side_effect=["wrong", key]))
    asyncio.run(mcp.verify_workspace("copy", pair=True))
    vault.set_password.assert_called_once_with(pairing.SERVICE, "copy", key)
    vault.get_password.return_value = key
    pairing.pair_tracker("copy", marker, interactive=False)
    assert key not in capsys.readouterr().out


def test_reject_wrong_copy(monkeypatch, vault):
    key = "b" * 64
    marker = "CF1:" + pairing.sign(key, b"pair:other")
    monkeypatch.setattr(pairing, "getpass", lambda _: key)
    with pytest.raises(ValueError, match="failed"):
        pairing.pair_tracker("copy", marker, interactive=True)
    vault.set_password.assert_not_called()


def test_unpaired_and_manual(vault):
    with pytest.raises(ValueError, match="private copy"):
        asyncio.run(mcp.verify_workspace(pairing.TEMPLATE_ID, pair=True))
    for marker in ("CF1:inactive", "invalid", "CF1:" + pairing.sign("fake", b"pair:copy")):
        with pytest.raises(ValueError):
            pairing.pair_tracker("copy", marker, interactive=False)
    pairing.pair_tracker("manual", "", interactive=True)
    vault.set_password.assert_not_called()
    vault.get_password.side_effect = [None, "legacy"]
    assert pairing.saved_key(vault, "manual") == "legacy"


@pytest.mark.skipif(not shutil.which("node"), reason="Optional Apps Script simulation needs Node")
def test_sheet_activation():
    script = Path(__file__).resolve().parents[1] / "integrations/google_sheets/Code.gs"
    harness = r"""
const crypto = require('node:crypto'), assert = require('node:assert/strict');
let cells = ['', 'CF1:inactive'], triggers = [], secret, dialogs = 0;
const ui = {ButtonSet:{YES_NO:1}, Button:{YES:1}, alert:()=>1, showModalDialog:()=>dialogs++};
const sheet = {getRange:()=>({getValue:()=>cells[1], setValues:v=>cells=v[0]})};
const book = {getId:()=>'copy',getSheetByName:()=>sheet};
const SpreadsheetApp = {getActive:()=>book,getUi:()=>ui,flush(){}};
const PropertiesService = {getScriptProperties:()=>({
  getProperty:()=>secret,setProperty:(_,v)=>secret=v,deleteProperty:()=>secret=null})};
const ScriptApp = {EventType:{ON_EDIT:1},getProjectTriggers:()=>triggers,
  newTrigger:name=>({forSpreadsheet:()=>({onEdit:()=>({create:()=>
    triggers.push({getHandlerFunction:()=>name,getEventType:()=>1})})})}),
  deleteTrigger:t=>triggers=triggers.filter(x=>x!==t)};
const HtmlService = {createHtmlOutput:()=>({setWidth:()=>({setHeight(){}})})};
const LockService = {getDocumentLock:()=>({waitLock(){},releaseLock(){}})};
const Utilities = {getUuid:crypto.randomUUID,base64Encode:b=>b.toString('base64'),
  computeHmacSha256Signature:(m,k)=>crypto.createHmac('sha256',k).update(m).digest()};
activateAutomation(); activateAutomation();
assert.equal(triggers.length,1); assert.equal(dialogs,1);
const first = secret;
disableAutomation();
assert.equal(triggers.length,0); assert.equal(secret,null); assert.equal(cells[1],'CF1:inactive');
activateAutomation();
assert.notEqual(first,secret);
console.log(JSON.stringify([secret,cells[1]]));
"""
    output = subprocess.check_output(
        ["node", "-"], input=script.read_text(encoding="utf8") + harness, text=True, encoding="utf8"
    )
    key, marker = json.loads(output)
    assert marker == "CF1:" + pairing.sign(key, b"pair:copy")
