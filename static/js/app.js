/**
 * IndumOli POS Web — app.js v2
 */

// ── Helpers de formato ──────────────────────────────────────────────────────
function formatMoney(amount) {
    return '$ ' + parseFloat(amount || 0).toLocaleString('es-AR', {
        minimumFractionDigits: 2, maximumFractionDigits: 2
    });
}

function formatDate(iso) {
    if (!iso) return '-';
    const d = new Date(iso);
    return d.toLocaleDateString('es-AR') + ' ' +
           d.toLocaleTimeString('es-AR', {hour:'2-digit', minute:'2-digit'});
}

function formatDateOnly(iso) {
    if (!iso) return '-';
    return new Date(iso).toLocaleDateString('es-AR');
}

// ── API helper ──────────────────────────────────────────────────────────────
async function apiRequest(url, method = 'GET', data = null) {
    const opts = { method, headers: { 'Content-Type': 'application/json' } };
    if (data) opts.body = JSON.stringify(data);
    const res = await fetch(url, opts);
    const json = await res.json();
    if (!res.ok) throw new Error(json.error || `HTTP ${res.status}`);
    return json;
}

// ── Notificaciones ──────────────────────────────────────────────────────────
const NOTIF_ICONS = { success:'✅', error:'❌', warning:'⚠️', info:'ℹ️' };

function showNotification(msg, type = 'info') {
    const n = document.createElement('div');
    n.className = `notification ${type}`;
    n.innerHTML = `<span>${NOTIF_ICONS[type]||'•'}</span><span>${msg}</span>`;
    document.body.appendChild(n);
    setTimeout(() => {
        n.style.animation = 'notifOut .26s ease forwards';
        setTimeout(() => n.remove(), 280);
    }, 3200);
}

// ── Sidebar (mobile) ────────────────────────────────────────────────────────
function toggleSidebar() {
    const s = document.getElementById('sidebar');
    const o = document.getElementById('sidebar-overlay');
    s.classList.toggle('open');
    o.classList.toggle('open');
}
function closeSidebar() {
    document.getElementById('sidebar')?.classList.remove('open');
    document.getElementById('sidebar-overlay')?.classList.remove('open');
}

// ── API ventas/recientes — fix column name ──────────────────────────────────
// El endpoint devuelve nombre en la key "COALESCE(c.nombre,'Consumidor Final')"
// Esta función normaliza la fila
function normalizeVentaRow(v) {
    return {
        id:         v.id,
        creado:     v.creado,
        cliente:    v["COALESCE(c.nombre,'Consumidor Final')"] || v.cliente || 'Consumidor Final',
        forma_pago: v.forma_pago || v["COALESCE(vm.forma_pago,'Efectivo')"] || 'Efectivo',
        total:      v.total
    };
}

// ── Reloj en status bar ──────────────────────────────────────────────────────
function updateClock() {
    const el = document.getElementById('status-time');
    if (el) {
        const now = new Date();
        el.textContent = '🕐 ' + now.toLocaleString('es-AR', {
            weekday: 'short', day:'2-digit', month:'2-digit',
            hour:'2-digit', minute:'2-digit', second:'2-digit'
        });
    }
}
updateClock();
setInterval(updateClock, 1000);
