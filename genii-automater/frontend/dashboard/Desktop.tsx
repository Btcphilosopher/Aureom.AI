import { useNavigate } from 'react-router-dom'
import { useApi } from '../components/api'
import { Button, Facts, Loaded, Note, Page, Panel } from '../components/ui'
import type { System } from './Settings'
import { Blocks } from './starters'

export function Desktop() {
  const system = useApi<System>('/system')
  const go = useNavigate()
  return (
    <Page title="Desktop Automation" about="For applications without an interface of their own. Automations get a separate display with only the applications you allow." actions={<Button onClick={() => go('/builder')}>Build a desktop workflow</Button>}>
      <Loaded query={system}>{({ desktop: d }) => (
        <Panel title="This installation">
          {!d.available && <Note kind="warning">Desktop automation is not available here: {d.detail}</Note>}
          <Facts rows={[
            ['State', d.available ? 'Available' : 'Unavailable'], ['Runs on', d.available && d.detail], ['May open', d.applications.length ? d.applications.join(', ') : 'No application is allowed yet'],
            ['Your own screen', d.host_display ? 'Allowed. Automations can see and use the display of the server.' : 'Out of reach. This is the default.'],
          ]} />
          <p className="muted small" style={{ marginTop: 14, maxWidth: '75ch' }}>Allowed applications are set where the server is started (GENII_DESKTOP_ALLOWED_APPS), so that no automation can widen its own reach. The separate display keeps windows, clipboard and keyboard apart. The applications still run under the account of the server.</p>
        </Panel>
      )}</Loaded>
      <Blocks categories={['Desktop']} />
    </Page>
  )
}
