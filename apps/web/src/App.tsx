import { useEffect, useState } from 'react'
import './style.css'

type Status = 'registering' | 'warmup' | 'active' | 'quarantine' | 'reanimate' | 'retire'
type Account = { id: number; handle: string; name: string; city: string; status: Status; anchor: boolean; platform: string; days: number }
const statusLabels: Record<Status, string> = { registering: 'Регистрация', warmup: 'Прогрев', active: 'Активен', quarantine: 'Карантин', reanimate: 'Восстановление', retire: 'Выведен' }
const initial: Account[] = [
  {id:1,handle:'@anna.morozova',name:'Анна Морозова',city:'Москва',status:'active',anchor:true,platform:'Instagram',days:48},
  {id:2,handle:'@daria.sokolova',name:'Дарья Соколова',city:'Казань',status:'active',anchor:true,platform:'Instagram',days:42},
  {id:3,handle:'@maria.volkova',name:'Мария Волкова',city:'Санкт-Петербург',status:'active',anchor:true,platform:'Instagram',days:37},
  {id:4,handle:'@olga.lebedeva',name:'Ольга Лебедева',city:'Екатеринбург',status:'active',anchor:true,platform:'Instagram',days:32},
  {id:5,handle:'@polina.smirnova',name:'Полина Смирнова',city:'Москва',status:'warmup',anchor:false,platform:'Instagram',days:9},
  {id:6,handle:'@ekaterina.ivanova',name:'Екатерина Иванова',city:'Новосибирск',status:'active',anchor:false,platform:'Instagram',days:25},
  {id:7,handle:'@alina.popova',name:'Алина Попова',city:'Казань',status:'quarantine',anchor:false,platform:'Instagram',days:15},
  {id:8,handle:'@sofia.kuznetsova',name:'София Кузнецова',city:'Санкт-Петербург',status:'registering',anchor:false,platform:'Instagram',days:1},
]

export default function App() {
  const [accounts, setAccounts] = useState(initial)
  const [status, setStatus] = useState('all'); const [anchor, setAnchor] = useState('all'); const [city, setCity] = useState('all')
  const [detail, setDetail] = useState<Account | null>(null)
  const [selected, setSelected] = useState<number[]>([]); const [builder, setBuilder] = useState(false)
  const [operation, setOperation] = useState<'status'|'anchor'>('status'); const [value, setValue] = useState('active')
  const [preview, setPreview] = useState(false); const [notice, setNotice] = useState('')
  useEffect(() => {
    if (!detail && !builder) return
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const dialog = document.querySelector<HTMLElement>('[role=dialog]')
    const focusable = () => Array.from(dialog?.querySelectorAll<HTMLElement>('button:not(:disabled), select:not(:disabled), input:not(:disabled), [tabindex]:not([tabindex="-1"])') ?? [])
    focusable()[0]?.focus()
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') { setDetail(null); setBuilder(false) }
      if (event.key !== 'Tab') return
      const elements = focusable()
      if (!elements.length) return
      if (event.shiftKey && document.activeElement === elements[0]) { event.preventDefault(); elements[elements.length - 1].focus() }
      else if (!event.shiftKey && document.activeElement === elements[elements.length - 1]) { event.preventDefault(); elements[0].focus() }
    }
    document.addEventListener('keydown', onKey)
    return () => { document.removeEventListener('keydown', onKey); previous?.focus() }
  }, [detail, builder])
  const filtered = accounts.filter(a => (status === 'all' || a.status === status) && (anchor === 'all' || a.anchor === (anchor === 'anchor')) && (city === 'all' || a.city === city))
  const chosen = accounts.filter(a => selected.includes(a.id))
  const changed = chosen.filter(a => operation === 'status' ? a.status !== value : a.anchor !== (value === 'true'))
  const toggle = (id: number) => { setSelected(s => s.includes(id) ? s.filter(x => x !== id) : [...s, id]); setPreview(false); setNotice('') }
  const apply = () => {
    if (!preview) return
    setAccounts(all => all.map(a => selected.includes(a.id) ? {...a, ...(operation === 'status' ? {status: value as Status} : {anchor: value === 'true'})} : a))
    setPreview(false); setBuilder(false); setSelected([]); setNotice(`Обновлено аккаунтов: ${changed.length}. Только демонстрационные данные.`)
  }
  return <div className="shell">
    <aside className="sidebar"><div className="brand"><span className="brand-mark">c</span><span>contento<small>publishing core</small></span></div><div className="nav-label">Рабочее пространство</div><nav aria-label="Основная навигация"><div className="nav-active"><span>▦</span> Аккаунты</div></nav><div className="sidebar-bottom"><span className="live-dot"/> Демо-режим <small>Данные не сохраняются</small></div></aside>
    <main className="main"><header className="topbar"><span>Рабочее пространство <span className="slash">/</span> Аккаунты</span><span className="demo-tag">Демонстрационные данные</span></header>
      <div className="content"><div className="page-heading"><div><div className="kicker">Управление сетью</div><h1>Аккаунты</h1><p>Обзор аккаунтов и управление их состоянием.</p></div><button className="primary" onClick={() => {setBuilder(true); setPreview(false)}}>Массовая операция <span>↗</span></button></div>
      <section className="summary" aria-label="Обзор аккаунтов"><div><span>Всего аккаунтов</span><strong>{accounts.length}</strong><small>В текущем списке</small></div><div><span>Активные</span><strong>{accounts.filter(a => a.status === 'active').length}</strong><small>Готовы к работе</small></div><div><span>Якорные</span><strong>{accounts.filter(a => a.anchor).length}</strong><small>Выделенные аккаунты</small></div><div><span>Требуют внимания</span><strong>{accounts.filter(a => a.status === 'quarantine').length}</strong><small>В карантине</small></div></section>
      <section className="directory"><div className="section-heading"><div><h2>Все аккаунты <span>{filtered.length}</span></h2><p>Выберите аккаунт, чтобы посмотреть подробности</p></div><div className="selection">Выбрано: <b>{selected.length}</b></div></div>
      <div className="filters"><label>Состояние<select value={status} onChange={e=>setStatus(e.target.value)}><option value="all">Все состояния</option>{Object.entries(statusLabels).map(([key,label])=><option key={key} value={key}>{label}</option>)}</select></label><label>Якорность<select value={anchor} onChange={e=>setAnchor(e.target.value)}><option value="all">Все аккаунты</option><option value="anchor">Якорные</option><option value="regular">Обычные</option></select></label><label>Город<select value={city} onChange={e=>setCity(e.target.value)}><option value="all">Все города</option>{[...new Set(accounts.map(a=>a.city))].sort().map(c=><option key={c}>{c}</option>)}</select></label><button className="reset" onClick={()=>{setStatus('all');setAnchor('all');setCity('all')}}>Сбросить</button></div>
      <div className="table-wrap"><table><thead><tr><th><input type="checkbox" aria-label="Выбрать все видимые аккаунты" checked={filtered.length>0 && filtered.every(a=>selected.includes(a.id))} onChange={e=>{setSelected(s=>e.target.checked ? [...new Set([...s,...filtered.map(a=>a.id)])] : s.filter(id=>!filtered.some(a=>a.id===id)));setPreview(false)}}/></th><th>Аккаунт</th><th>Состояние</th><th>Тип</th><th>Город</th><th>Дней в системе</th><th><span className="sr-only">Открыть</span></th></tr></thead><tbody>{filtered.map(a=><tr key={a.id}><td><input type="checkbox" aria-label={`Выбрать ${a.handle}`} checked={selected.includes(a.id)} onChange={()=>toggle(a.id)}/></td><td><button className="account-button" onClick={()=>setDetail(a)}><span className={`avatar avatar-${a.id%4}`}>{a.name.split(' ').map(x=>x[0]).join('')}</span><span><b>{a.name}</b><small>{a.handle}</small></span></button></td><td><span className={`status status-${a.status}`}><i/>{statusLabels[a.status]}</span></td><td>{a.anchor ? <span className="anchor">✦ Якорный</span> : <span className="muted">Обычный</span>}</td><td>{a.city}</td><td className="muted">{a.days} дн.</td><td className="chevron">›</td></tr>)}</tbody></table>{filtered.length===0 && <p className="empty">Нет аккаунтов по выбранным фильтрам. Измените параметры поиска.</p>}</div><div className="table-footer">Показано {filtered.length} из {accounts.length} аккаунтов <span>Демо-данные</span></div></section>
      {notice && <p role="status" className="notice">{notice}</p>}
      </div></main>
    {detail && <div className="overlay" onClick={()=>setDetail(null)}><section role="dialog" aria-modal="true" aria-labelledby="detail-title" className="drawer" onClick={e=>e.stopPropagation()}><button className="close" aria-label="Закрыть карточку" onClick={()=>setDetail(null)}>×</button><span className={`avatar big avatar-${detail.id%4}`}>{detail.name.split(' ').map(x=>x[0]).join('')}</span><h2 id="detail-title">{detail.name}</h2><p className="muted">{detail.handle}</p><div className="detail-list"><div><span>Состояние</span><b>{statusLabels[detail.status]}</b></div><div><span>Тип аккаунта</span><b>{detail.anchor ? 'Якорный' : 'Обычный'}</b></div><div><span>Город</span><b>{detail.city}</b></div><div><span>Платформа</span><b>{detail.platform}</b></div><div><span>Дней в системе</span><b>{detail.days}</b></div></div><p className="hint">Данные представлены для демонстрации интерфейса.</p></section></div>}
    {builder && <div className="overlay" onClick={()=>setBuilder(false)}><section role="dialog" aria-modal="true" aria-labelledby="builder-title" className="drawer builder" onClick={e=>e.stopPropagation()}><button className="close" aria-label="Закрыть конструктор" onClick={()=>setBuilder(false)}>×</button><div className="kicker">Групповое действие</div><h2 id="builder-title">Массовая операция</h2><p className="description">Измените данные выбранных аккаунтов за одно действие. Сначала проверьте предварительный результат.</p><div className="step"><span>1</span><div><b>Аккаунты</b><p>Выбрано в списке: {selected.length}</p>{chosen.length>0 && <div className="selected-list">{chosen.map(a=><span key={a.id}>{a.handle}</span>)}</div>}</div></div><div className="step"><span>2</span><div className="fields"><b>Действие</b><label>Операция<select value={operation} onChange={e=>{const op=e.target.value as 'status'|'anchor';setOperation(op);setValue(op==='status'?'active':'true');setPreview(false)}}><option value="status">Изменить состояние</option><option value="anchor">Изменить якорность</option></select></label><label>Новое значение<select value={value} onChange={e=>{setValue(e.target.value);setPreview(false)}}>{operation==='status' ? Object.entries(statusLabels).map(([k,v])=><option key={k} value={k}>{v}</option>) : <><option value="true">Якорный</option><option value="false">Обычный</option></>}</select></label></div></div><div className="step"><span>3</span><div><b>Предварительный просмотр</b><p>Пробный расчёт не изменяет данные.</p><button className="secondary" disabled={!selected.length} onClick={()=>setPreview(true)}>Показать dry-run</button></div></div>{preview && <div className="preview" role="status"><b>Результат dry-run</b><p>Будет изменено: {changed.length} из {chosen.length}</p><ul>{chosen.map(a=><li key={a.id}><span>{a.handle}</span><span>{operation==='status' ? statusLabels[a.status] : a.anchor?'Якорный':'Обычный'} → {operation==='status' ? statusLabels[value as Status] : value==='true'?'Якорный':'Обычный'}</span></li>)}</ul><p>Демонстрация: серверные проверки и правила переходов не выполняются.</p></div>}<div className="drawer-actions"><button className="secondary" onClick={()=>setBuilder(false)}>Отмена</button><button className="primary" disabled={!preview || changed.length===0} onClick={apply}>Применить изменения</button></div></section></div>}
  </div>
}
