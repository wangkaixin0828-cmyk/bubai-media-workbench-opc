window.__ModuleLoader__.load({
  id: 'dsh-bubai-media-workbench',
  factory: (require) => {
    const React = require('react')
    const h = React.createElement
    const title = '不白自媒体工作台'
    const path = '/bubai-media-workbench/'
    const repository = 'https://github.com/wangkaixin0828-cmyk/bubai-media-workbench-opc'
    const panel = {
      flex: '1 1 auto', minHeight: 0, minWidth: 0,
      width: '100%', height: '100%', display: 'flex',
    }
    const center = {
      width: '100%', minWidth: 0, padding: 'clamp(16px, 4vw, 48px)',
      display: 'grid', placeItems: 'center', boxSizing: 'border-box', overflow: 'auto',
    }
    const card = {
      width: 'min(100%, 540px)', display: 'grid', gap: '16px', overflowWrap: 'anywhere',
    }
    const primary = {
      width: 'fit-content', maxWidth: '100%', padding: '8px 16px', border: 0,
      borderRadius: '8px', background: '#5366c8', color: '#fff', cursor: 'pointer',
      font: 'inherit',
    }

    async function setup(options) {
      const response = await fetch(path + '_setup', options)
      const data = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(data.error || '工作台暂时无法连接，请刷新后重试。')
      return data
    }

    function makePanel(pickDirectory) {
      return function BusinessPanel() {
        const [view, setView] = React.useState('loading')
        const [error, setError] = React.useState('')
        const [seedDemo, setSeedDemo] = React.useState(false)
        const setupToken = React.useRef('')

        const refresh = React.useCallback(async () => {
          setView('loading')
          setError('')
          try {
            const result = await setup()
            setupToken.current = result.setupToken || ''
            setView(result.configured ? 'ready' : 'empty')
          } catch (error) {
            setError(error.message)
            setView('unavailable')
          }
        }, [])
        React.useEffect(() => { void refresh() }, [refresh])

        async function choose() {
          setView('picking')
          setError('')
          try {
            const folder = await pickDirectory()
            if (!folder) {
              setView('empty')
              return
            }
            setView('initializing')
            await setup({
              method: 'POST',
              headers: { 'Content-Type': 'application/json', 'X-Bubai-Setup': setupToken.current },
              body: JSON.stringify({ folder, seedDemo }),
            })
            setView('ready')
          } catch (error) {
            setError(error.message)
            setView('empty')
          }
        }

        if (view === 'ready') {
          return h('div', { style: panel },
            h('iframe', {
              src: path, title, referrerPolicy: 'same-origin',
              style: { display: 'block', flex: '1 1 auto', width: '100%', height: '100%', minHeight: 0, border: 0 },
            }))
        }

        return h('div', { style: { ...panel, ...center } },
          h('section', { style: card, 'aria-labelledby': 'bubai-workbench-heading' },
            h('h1', { id: 'bubai-workbench-heading', style: { fontSize: 'clamp(22px, 4vw, 32px)', margin: 0 } }, title),
            view === 'loading' && h('p', { role: 'status', style: { margin: 0 } }, '正在打开工作台…'),
            error && h('p', { role: 'alert', style: { margin: 0 } }, error),
            view === 'unavailable' && h('button', { type: 'button', style: primary, onClick: refresh }, '重新连接'),
            ['empty', 'picking', 'initializing'].includes(view) && h(React.Fragment, null,
              h('p', { style: { margin: 0 } }, '选择资料文件夹后，就可以管理选题、稿件、剪辑任务、成片和复盘。工作台会在所选位置保存资料。'),
              h('label', { style: { display: 'flex', alignItems: 'center', gap: '8px' } },
                h('input', {
                  type: 'checkbox', checked: seedDemo, disabled: view !== 'empty',
                  onChange: event => setSeedDemo(event.target.checked),
                }), '载入演示资料'),
              h('button', { type: 'button', style: primary, disabled: view !== 'empty', onClick: choose }, '选择资料文件夹'),
              view === 'picking' && h('p', { role: 'status', style: { margin: 0 } }, '请在系统窗口选择资料文件夹。'),
              view === 'initializing' && h('p', { role: 'status', style: { margin: 0 } }, '正在设置资料位置…'))))
      }
    }

    function apply(ctx) {
      const BusinessPanel = makePanel(() => ctx.uiWorkspace.pickDirectory())
      ctx.effect(() => ctx.desktopWorkbenches.register({
        title, repository, customFrame: true,
        description: '管理选题、文案、剪辑任务、成片和复盘。',
      }, BusinessPanel), title)
    }

    return { apply, inject: ['desktopWorkbenches', 'uiWorkspace'] }
  },
})
