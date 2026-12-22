# Candidate Feedback

**Work in progress**

I'm building an open-source AI assistant to help recruiters give candidates
personalized, constructive feedback after an interview.

When a recruiter marks an application as **Rejected** in Google Sheets, the
assistant will turn the interview notes into a Gmail draft. It will highlight
specific strengths and areas for improvement, filter out personal or biased
remarks, and flag sensitive cases for review. The recruiter will decide what
to edit and whether to send the email.

I'm using Python and LangGraph to coordinate the workflow, Ollama to run the
AI model locally, and MCP to connect Google Sheets and Gmail.

I'll update this README with setup instructions, usage examples, and a demo
once I finish the project.

## License

[MIT](LICENSE)
