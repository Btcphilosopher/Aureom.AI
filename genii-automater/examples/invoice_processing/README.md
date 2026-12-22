# Invoice processing

Reads every invoice in a folder (PDF, Word, Excel, images and scans), checks the arithmetic, dates and duplicates,
and writes a consolidated workbook and a report. Your invoices are only read.

```bash
genii-automater samples invoices ./invoices
genii automate "extract every invoice from this folder and produce an Excel summary" -f ./invoices
```

Eight sample invoices use different layouts, currencies and number formats, and one is a scan. Three hold a seeded
problem: a total that does not add up, a duplicate, and text that tries to instruct an automated reader. The report
names each one; none is corrected silently. Give `known_suppliers` in the workflow a list of approved names to have
others flagged as well.

To keep it as a saved automation, import the workflow and run it on any folder:

```bash
genii-automater import examples/invoice_processing/workflow.json
genii-automater run AUTOMATION_ID -f folder=./invoices
```

## Entering them in your accounting system

Connect the system's REST API once. `category` tells GENII what it is, `fields` how your system names each value, and
`key` what makes an invoice the same invoice, so that it is never entered twice:

```bash
genii-automater secret set accounting-token
```

```json
{
  "base_url": "https://accounting.example.com",
  "category": "Accounting",
  "auth": {"type": "bearer", "token": "secret://accounting-token"},
  "operations": {
    "enter_bill": {
      "method": "POST",
      "path": "/api/bills",
      "description": "Enter a supplier bill",
      "key": ["vendor", "invoice_no"],
      "fields": [
        {"name": "vendor", "label": "Supplier name", "required": true},
        {"name": "invoice_no", "label": "Invoice number", "required": true},
        {"name": "issued", "label": "Invoice date", "type": "date", "required": true},
        {"name": "currency", "label": "Currency", "required": true},
        {"name": "total", "label": "Gross amount", "type": "number", "required": true}
      ]
    }
  }
}
```

```bash
genii-automater connector add books rest accounting.json
genii automate "extract the information from these invoices and enter it into our accounting system" -f ./invoices
```

One approval shows every entry as it will be sent. Invoices that failed a check are not entered; the workbook lists
them. This has been tested with a local accounting service, not with a commercial product.

Demonstration B does the same and then checks the files outside the engine: `genii-automater demo b --approve`.
