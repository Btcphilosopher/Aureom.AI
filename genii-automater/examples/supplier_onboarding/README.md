# Supplier onboarding

Completes supplier registration forms from an approved company spreadsheet. Every value shows the cell it came from and
how certain the match is. What the spreadsheet does not say is asked, never made up. Declarations and signatures
are left to a person.

```bash
genii-automater samples forms ./forms
genii automate "complete these supplier registration forms using the company spreadsheet" -f ./forms
```

The run stops twice: to ask for the answers the spreadsheet lacks, and to show the finished form for approval. The blank
forms stay as they are; completed copies are written to the run's folder.

The same works for a form on a website. Preparing fills it without submitting; submitting is a separate step that needs
approval of exactly the values shown:

```bash
genii automate "fill in the registration form at https://portal.example.com/register and submit it" -f ./forms/company-information.xlsx
```

Demonstration A completes the PDF form and then the same registration on a local supplier portal:
`genii-automater demo a`.
