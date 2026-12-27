# Google credentials for Candidate Feedback

You need one **Desktop OAuth JSON file** to connect the wizard to Google Sheets
and Gmail. Use a test account and fictional candidates. The offline demo skips this guide.

**Already at “Path to the downloaded JSON”?** Leave the terminal open.
Complete steps 1–4 in your browser, then return to that prompt.

## 1. Create a project

Open [Google Cloud Console](https://console.cloud.google.com/). Click the
project selector beside the Google Cloud logo, then **New project**.
Name it **Candidate Feedback**, click **Create** and select it in the top bar.

![Project selector with New project in the upper right](images/google/select.png)

## 2. Enable four services

Open each link below. Check the project name at the top, then click **Enable**.
If you see **Manage** or **Disable**, that service is already enabled.

| Product | Google API | MCP server |
| --- | --- | --- |
| Gmail | [Gmail API](https://console.cloud.google.com/apis/library/gmail.googleapis.com) | [Gmail MCP API](https://console.cloud.google.com/apis/library/gmailmcp.googleapis.com) |
| Sheets | [Google Sheets API](https://console.cloud.google.com/apis/library/sheets.googleapis.com) | [Google Sheets MCP API](https://console.cloud.google.com/apis/library/sheetsmcp.googleapis.com) |

## 3. Allow your account to sign in

1. Open [Google Auth Platform](https://console.cloud.google.com/auth/overview).
   Click **Get started**. If the app is already configured, skip to item 3.
2. Enter **Candidate Feedback** as the app name. Use your email for support and
   contact information. For a personal Gmail account, choose **External**.
   Review the terms, finish the form and click **Create**.
3. Open [Audience](https://console.cloud.google.com/auth/audience). Leave the
   app in **Testing**. Scroll down to **Test users**.
4. Click **Add users**, enter the exact email you will use in the wizard
   and click **Save**. Include your own account even if you created the project.

![Test users section with the Add users button](images/google/add.png)

## 4. Download the credentials

Open [Clients](https://console.cloud.google.com/auth/clients) and click **Create client**.

![Clients toolbar with Create client](images/google/create.png)

Choose **Desktop app** and enter a name such as **Candidate Feedback CLI**.

![Create OAuth client ID form with Desktop app selected](images/google/desktop.png)

1. Check **Use this client for an AI-powered agent** below the name.
   [Google requires this for Workspace MCP](https://developers.google.com/workspace/guides/configure-mcp-servers).
2. Click **Create**, then **Download JSON** before closing the confirmation dialog.
3. Save the file somewhere private outside the repository. Never commit it or share its contents.

## 5. Finish setup in the terminal

If setup is already open, stay in that session. Otherwise run this from the cloned folder.

```sh
uv run candidate-feedback setup
```

- **Your spreadsheet URL or ID** — [Make a private copy of the tracker](https://docs.google.com/spreadsheets/d/1Ad-xTmuhgAOqgmBgk7bYp2d2LihW7paqYV-Bxe-Kuek/copy)
  with your test account. Paste the URL of your copy.
- **Path to the downloaded JSON** — Paste the file path, for example
  `C:\Users\Alex\Downloads\client_secret_example.json` or
  `~/Downloads/client_secret_example.json`. Use your actual filename.
- **Google sign-in** — Choose the test email from step 3. Review the requested
  spreadsheet and Gmail draft permissions. Only approve the app you created.
- **Pairing key** — When prompted, open **Candidate Feedback → Activate Automation**
  in your copy. Review the script permissions. Keep the key dialog open, press
  Enter in the terminal and paste the key at the hidden prompt.

Look for **Sheets and Gmail verified**. Confirm saving, install the dependencies
printed by the wizard and [start the workflow](../integrations/google_sheets/README.md#each-session).
Setup itself creates no drafts.

## If you're stuck

| What you see | What to do |
| --- | --- |
| Express Mode trial ended | Open the [project selector](https://console.cloud.google.com/projectselector2/home/dashboard) with a standard Google Cloud account. This guide uses Workspace APIs. You can skip Gemini Express Mode. |
| 403 access_denied during sign-in | Check the test email in step 3 and the project used in step 4. Press Q or Esc in the terminal to retry. |
| Invalid desktop credentials | Download a Desktop app client from step 4. A Web client, service account or Gemini API key will not work. |
| Google check failed | Verify all four services and the AI agent checkbox. Check that your account can edit the copy and that its tab is named Applications. Allow time for new settings to take effect. |
| Login expires after a week | [Testing credentials can expire after seven days](https://developers.google.com/identity/protocols/oauth2#expiration). Run `uv run --extra cloud candidate-feedback google-auth --login` to sign in again. |
