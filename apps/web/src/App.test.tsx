import { test, expect } from 'vitest'

import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import App from './App'

test('фильтрует список по состоянию, якорности и городу и открывает карточку', async () => {
  const user = userEvent.setup()
  render(<App />)
  await user.selectOptions(screen.getByLabelText('Состояние'), 'active')
  await user.selectOptions(screen.getByLabelText('Якорность'), 'anchor')
  await user.selectOptions(screen.getByLabelText('Город'), 'Москва')
  expect(screen.getByText('@anna.morozova')).toBeInTheDocument()
  expect(screen.queryByText('@daria.sokolova')).not.toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: /anna.morozova/i }))
  expect(within(screen.getByRole('dialog')).getByText('Москва')).toBeInTheDocument()
})

test('массовое изменение требует актуального dry-run и применяется только после подтверждения', async () => {
  const user = userEvent.setup()
  render(<App />)
  await user.click(screen.getByRole('checkbox', { name: 'Выбрать @polina.smirnova' }))
  await user.click(screen.getByRole('button', { name: /массовая операция/i }))
  const dialog = screen.getByRole('dialog')
  const apply = within(dialog).getByRole('button', { name: 'Применить изменения' })
  expect(apply).toBeDisabled()
  await user.click(within(dialog).getByRole('button', { name: 'Показать dry-run' }))
  expect(within(dialog).getByText('Будет изменено: 1 из 1')).toBeInTheDocument()
  expect(apply).toBeEnabled()
  await user.selectOptions(within(dialog).getByLabelText('Новое значение'), 'quarantine')
  expect(apply).toBeDisabled()
  await user.click(within(dialog).getByRole('button', { name: 'Показать dry-run' }))
  await user.click(apply)
  expect(screen.getByRole('status')).toHaveTextContent('Обновлено аккаунтов: 1')
  expect(screen.getByRole('button', { name: /polina.smirnova/i }).closest('tr')).toHaveTextContent('Карантин')
})

test('позволяет просмотреть и применить смену якорности в демо-данных', async () => {
  const user = userEvent.setup()
  render(<App />)
  await user.click(screen.getByRole('checkbox', { name: 'Выбрать @ekaterina.ivanova' }))
  await user.click(screen.getByRole('button', { name: /массовая операция/i }))
  const dialog = screen.getByRole('dialog')
  await user.selectOptions(within(dialog).getByLabelText('Операция'), 'anchor')
  await user.click(within(dialog).getByRole('button', { name: 'Показать dry-run' }))
  expect(within(dialog).getByText('Обычный → Якорный')).toBeInTheDocument()
  await user.click(within(dialog).getByRole('button', { name: 'Применить изменения' }))
  expect(screen.getByRole('button', { name: /ekaterina.ivanova/i }).closest('tr')).toHaveTextContent('Якорный')
})
