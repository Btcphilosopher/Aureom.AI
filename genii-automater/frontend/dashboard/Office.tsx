import { Page } from '../components/ui'
import { Blocks, Starters } from './starters'

export const OfficeEngine = () => (
  <Page title="Office Engine" about="Works with Excel, Word, PowerPoint, PDF and email. Results are new files. An original is only changed after approval.">
    <Starters title="Start with" ids={['performance_report', 'batch_documents', 'merge_pdfs', 'compare_files', 'email_replies']} />
    <Blocks categories={['Spreadsheets', 'Office', 'Email']} />
  </Page>
)
