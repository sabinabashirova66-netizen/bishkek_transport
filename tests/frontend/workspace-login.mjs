export const dispatcherPassword = process.env.AKZHAR_DISPATCHER_PASSWORD || 'Akzhar-dispatch-demo'

export async function signIn(request, username = 'dispatcher', password = dispatcherPassword) {
  const response = await request.post('/api/v1/session', { data: { username, password } })
  if (!response.ok()) throw new Error(`Не удалось войти: ${response.status()} ${await response.text()}`)
}

export async function signInFromPage(page, username, password) {
  await page.getByLabel('Логин', { exact: true }).fill(username)
  await page.getByLabel('Пароль', { exact: true }).fill(password)
  await page.getByRole('button', { name: 'Войти', exact: true }).click()
}
