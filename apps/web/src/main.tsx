import React from 'react'
import ReactDOM from 'react-dom/client'
import './style.css'

function App() {
  return <main>
    <header><span className="eyebrow">Учебный прототип · Бишкек</span><h1>Диспетчерская · Ак-Жар</h1></header>
    <section aria-labelledby="status-title">
      <h2 id="status-title">Основа проекта готова</h2>
      <p>Контракт API зафиксирован. Данные маршрута и рабочие экраны появятся в следующих сессиях.</p>
      <p className="note">Показатели маршрута № 31 здесь пока не представлены.</p>
    </section>
  </main>
}

ReactDOM.createRoot(document.getElementById('root')!).render(<React.StrictMode><App /></React.StrictMode>)
