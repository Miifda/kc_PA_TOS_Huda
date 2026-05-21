"""
app.py
Flask application untuk Sistem Pemesanan Produk — versi lengkap.

Arsitektur:
- Storefront publik di / (browse, cart, checkout, tracking)
- Admin panel di /admin/* (CRUD produk, pelanggan, pesanan, laporan)

Fitur Customer:
- Browse produk dengan kategori & search
- Tambah ke keranjang (session-based, no login needed)
- Update qty / hapus item dari keranjang
- Checkout — buat order tanpa register
- Tracking pesanan via nomor order

Fitur Admin:
- Login/logout berbasis session + password hash
- Dashboard ringkasan
- CRUD produk (+ filter, search, gambar URL)
- CRUD pelanggan (+ search)
- Manajemen pesanan (buat manual, lihat detail, update status, filter)
- Laporan penjualan + produk terlaris
- Auto-update stok & rollback saat dibatalkan
"""

from functools import wraps
from flask import (
    Flask, render_template, request, redirect, url_for,
    session, flash, abort
)
from werkzeug.security import check_password_hash
from jinja2 import DictLoader

import database as db

app = Flask(__name__)
app.secret_key = 'ganti-dengan-secret-key-yang-aman-ini-cuma-untuk-demo'


# =============================================================================
# HELPER & FILTER JINJA
# =============================================================================
def admin_required(f):
    """Decorator: redirect ke /admin/login jika belum login admin."""
    @wraps(f)
    def wrapper(*args, **kwargs):
        if 'admin_id' not in session:
            flash('Silakan login terlebih dahulu.', 'warning')
            return redirect(url_for('admin_login'))
        return f(*args, **kwargs)
    return wrapper


@app.template_filter('rupiah')
def format_rupiah(value):
    """Format angka jadi 'Rp 1.500.000'."""
    try:
        return f"Rp {int(float(value)):,}".replace(',', '.')
    except (ValueError, TypeError):
        return value


@app.template_filter('tgl_id')
def format_tanggal_id(value):
    """Format datetime jadi '15/05/2026 14:30'."""
    if not value:
        return '-'
    try:
        return value.strftime('%d/%m/%Y %H:%M')
    except AttributeError:
        return str(value)


@app.context_processor
def inject_globals():
    """Variabel global untuk semua template."""
    return {
        'admin_nama':    session.get('admin_nama', ''),
        'is_logged_in':  'admin_id' in session,
        # Kategori untuk navigasi storefront — di-cache per request
        'nav_kategori':  db.get_all_kategori() if request.endpoint and request.endpoint.startswith('shop') else [],
    }


# =============================================================================
# HELPER CART (session-based)
# =============================================================================
def get_cart():
    """Get current cart dict from session. Format: {produk_id: qty}."""
    return session.get('cart', {})


def save_cart(cart):
    """Save cart back to session (perlu konversi key ke str karena session JSON)."""
    session['cart'] = {str(k): v for k, v in cart.items()}
    session.modified = True


def cart_items_detail():
    """Get list of cart items with full product info + subtotal + total."""
    cart = get_cart()
    items = []
    total = 0
    for pid_str, qty in cart.items():
        produk = db.get_produk_by_id(int(pid_str))
        if produk:
            subtotal = float(produk['harga']) * qty
            items.append({
                'id':         produk['id'],
                'nama':       produk['nama'],
                'harga':      float(produk['harga']),
                'qty':        qty,
                'subtotal':   subtotal,
                'gambar_url': produk.get('gambar_url'),
                'stok':       produk['stok'],
            })
            total += subtotal
    return items, total


# =============================================================================
# STOREFRONT — HOMEPAGE & PRODUCT
# =============================================================================
@app.route('/')
def shop_index():
    search      = request.args.get('search', '').strip()
    kategori_id = request.args.get('kategori', '').strip()
    kategori_id = int(kategori_id) if kategori_id.isdigit() else None

    if search or kategori_id:
        produk_list = db.get_all_produk(search=search or None, kategori_id=kategori_id)
    else:
        produk_list = db.get_produk_featured(limit=12)

    selected_kategori_nama = None
    if kategori_id:
        for k in db.get_all_kategori():
            if k['id'] == kategori_id:
                selected_kategori_nama = k['nama']
                break

    return render_template(
        'shop_index.html',
        produk_list=produk_list,
        selected_kategori_nama=selected_kategori_nama,
    )


@app.route('/produk/<int:produk_id>')
def shop_produk_detail(produk_id):
    produk = db.get_produk_by_id(produk_id)
    if not produk:
        abort(404)
    return render_template('shop_produk_detail.html', produk=produk)


# =============================================================================
# STOREFRONT — CART
# =============================================================================
@app.route('/cart')
def shop_cart():
    items, total = cart_items_detail()
    return render_template('shop_cart.html', cart_items=items, total=total)


@app.route('/cart/add/<int:produk_id>', methods=['POST'])
def shop_add_to_cart(produk_id):
    produk = db.get_produk_by_id(produk_id)
    if not produk:
        flash('Produk tidak ditemukan.', 'danger')
        return redirect(url_for('shop_index'))
    if produk['stok'] <= 0:
        flash(f'Maaf, "{produk["nama"]}" sedang habis.', 'warning')
        return redirect(url_for('shop_produk_detail', produk_id=produk_id))

    try:
        qty = int(request.form.get('qty', 1))
        if qty < 1:
            qty = 1
    except ValueError:
        qty = 1

    cart = get_cart()
    key  = str(produk_id)
    new_qty = cart.get(key, 0) + qty
    if new_qty > produk['stok']:
        flash(f'Stok hanya tersedia {produk["stok"]} unit.', 'warning')
        new_qty = produk['stok']
    cart[key] = new_qty
    save_cart(cart)

    flash(f'"{produk["nama"]}" ditambahkan ke keranjang ({qty} unit).', 'success')

    # Tombol "Beli Sekarang" → langsung ke checkout
    if request.form.get('buy_now'):
        return redirect(url_for('shop_checkout'))
    return redirect(url_for('shop_produk_detail', produk_id=produk_id))


@app.route('/cart/update/<int:produk_id>', methods=['POST'])
def shop_update_cart(produk_id):
    action = request.form.get('action', '')
    cart   = get_cart()
    key    = str(produk_id)

    if key not in cart:
        return redirect(url_for('shop_cart'))

    produk = db.get_produk_by_id(produk_id)
    if not produk:
        del cart[key]
        save_cart(cart)
        return redirect(url_for('shop_cart'))

    if action == 'inc':
        if cart[key] < produk['stok']:
            cart[key] += 1
        else:
            flash(f'Stok maksimum {produk["stok"]} unit.', 'warning')
    elif action == 'dec':
        cart[key] -= 1
        if cart[key] <= 0:
            del cart[key]

    save_cart(cart)
    return redirect(url_for('shop_cart'))


@app.route('/cart/remove/<int:produk_id>', methods=['POST'])
def shop_remove_from_cart(produk_id):
    cart = get_cart()
    key = str(produk_id)
    if key in cart:
        del cart[key]
        save_cart(cart)
        flash('Item dihapus dari keranjang.', 'info')
    return redirect(url_for('shop_cart'))


# =============================================================================
# STOREFRONT — CHECKOUT
# =============================================================================
@app.route('/checkout', methods=['GET', 'POST'])
def shop_checkout():
    items, total = cart_items_detail()

    if not items:
        flash('Keranjang Anda kosong. Tambahkan produk dulu ya!', 'warning')
        return redirect(url_for('shop_index'))

    if request.method == 'POST':
        nama    = request.form.get('nama', '').strip()
        telepon = request.form.get('telepon', '').strip()
        email   = request.form.get('email', '').strip()
        alamat  = request.form.get('alamat', '').strip()
        catatan = request.form.get('catatan', '').strip()
        payment = request.form.get('payment', 'transfer')

        if not nama or not telepon or not alamat:
            flash('Nama, telepon, dan alamat wajib diisi.', 'danger')
            return render_template('shop_checkout.html', cart_items=items, total=total)

        # Buat pelanggan baru
        db.create_pelanggan(nama, email, telepon, alamat)
        # Get pelanggan_id yang baru saja dibuat (cari by telepon — atau ambil ID terakhir)
        # Pakai cara sederhana: ambil pelanggan dengan nama+telepon terbaru
        all_pelanggan = db.get_all_pelanggan()
        pelanggan_id = None
        for p in all_pelanggan:
            if p['nama'] == nama and p['telepon'] == telepon:
                pelanggan_id = p['id']
                break

        if not pelanggan_id:
            flash('Gagal menyimpan data pelanggan.', 'danger')
            return render_template('shop_checkout.html', cart_items=items, total=total)

        # Buat pesanan
        order_items = [{'produk_id': it['id'], 'qty': it['qty']} for it in items]
        full_catatan = f"[{payment.upper()}] {catatan}".strip()
        pesanan_id, err = db.create_pesanan(pelanggan_id, order_items, full_catatan)

        if err:
            flash(f'Gagal membuat pesanan: {err}', 'danger')
            return render_template('shop_checkout.html', cart_items=items, total=total)

        # Clear cart
        session.pop('cart', None)

        return render_template(
            'shop_order_success.html',
            pesanan_id=pesanan_id, total=total, nama=nama,
        )

    return render_template('shop_checkout.html', cart_items=items, total=total)


# =============================================================================
# STOREFRONT — TRACKING
# =============================================================================
@app.route('/tracking')
def shop_tracking():
    kode = request.args.get('kode', '').strip()
    pesanan = None
    detail = []
    if kode and kode.isdigit():
        pesanan = db.get_pesanan_by_id(int(kode))
        if pesanan:
            detail = db.get_detail_pesanan(int(kode))
    return render_template('shop_tracking.html', pesanan=pesanan, detail=detail, kode=kode)


# =============================================================================
# ADMIN — AUTH
# =============================================================================
@app.route('/admin')
def admin_index():
    if 'admin_id' in session:
        return redirect(url_for('admin_dashboard'))
    return redirect(url_for('admin_login'))


@app.route('/admin/login', methods=['GET', 'POST'])
def admin_login():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')

        if not username or not password:
            flash('Username dan password wajib diisi.', 'danger')
            return render_template('admin_login.html')

        admin = db.get_admin_by_username(username)
        if admin and check_password_hash(admin['password_hash'], password):
            session['admin_id']   = admin['id']
            session['admin_nama'] = admin['nama_lengkap']
            flash(f'Selamat datang, {admin["nama_lengkap"]}!', 'success')
            return redirect(url_for('admin_dashboard'))
        else:
            flash('Username atau password salah.', 'danger')

    return render_template('admin_login.html')


@app.route('/admin/logout')
def admin_logout():
    session.pop('admin_id', None)
    session.pop('admin_nama', None)
    flash('Anda telah logout.', 'info')
    return redirect(url_for('admin_login'))


# =============================================================================
# ADMIN — DASHBOARD
# =============================================================================
@app.route('/admin/dashboard')
@admin_required
def admin_dashboard():
    stats = db.get_dashboard_stats()
    pesanan_terbaru = db.get_all_pesanan()[:5]
    sales_chart = db.get_sales_last_7_days()
    top_produk = db.get_top_produk_dashboard(limit=5)
    return render_template(
        'admin_dashboard.html',
        stats=stats,
        pesanan_terbaru=pesanan_terbaru,
        sales_chart=sales_chart,
        top_produk=top_produk,
    )


# =============================================================================
# ADMIN — PRODUK
# =============================================================================
@app.route('/admin/produk')
@admin_required
def admin_produk_list():
    search      = request.args.get('search', '').strip()
    kategori_id = request.args.get('kategori', '').strip()
    kategori_id = int(kategori_id) if kategori_id.isdigit() else None

    produk_list = db.get_all_produk(search=search or None, kategori_id=kategori_id)
    kategori    = db.get_all_kategori()
    return render_template(
        'admin_produk_list.html',
        produk_list=produk_list,
        kategori=kategori,
        search=search,
        selected_kategori=kategori_id,
    )


@app.route('/admin/produk/tambah', methods=['GET', 'POST'])
@admin_required
def admin_produk_tambah():
    if request.method == 'POST':
        try:
            nama        = request.form['nama'].strip()
            deskripsi   = request.form.get('deskripsi', '').strip()
            harga       = float(request.form['harga'])
            stok        = int(request.form['stok'])
            kategori_id = request.form.get('kategori_id') or None
            kategori_id = int(kategori_id) if kategori_id else None
            gambar_url  = request.form.get('gambar_url', '').strip()

            if not nama or harga < 0 or stok < 0:
                flash('Data tidak valid.', 'danger')
            else:
                db.create_produk(nama, deskripsi, harga, stok, kategori_id, gambar_url)
                flash(f'Produk "{nama}" berhasil ditambahkan.', 'success')
                return redirect(url_for('admin_produk_list'))
        except (ValueError, KeyError) as e:
            flash(f'Input tidak valid: {e}', 'danger')

    kategori = db.get_all_kategori()
    return render_template('admin_produk_form.html', produk=None, kategori=kategori, mode='Tambah')


@app.route('/admin/produk/edit/<int:produk_id>', methods=['GET', 'POST'])
@admin_required
def admin_produk_edit(produk_id):
    produk = db.get_produk_by_id(produk_id)
    if not produk:
        abort(404)

    if request.method == 'POST':
        try:
            nama        = request.form['nama'].strip()
            deskripsi   = request.form.get('deskripsi', '').strip()
            harga       = float(request.form['harga'])
            stok        = int(request.form['stok'])
            kategori_id = request.form.get('kategori_id') or None
            kategori_id = int(kategori_id) if kategori_id else None
            gambar_url  = request.form.get('gambar_url', '').strip()

            if not nama or harga < 0 or stok < 0:
                flash('Data tidak valid.', 'danger')
            else:
                db.update_produk(produk_id, nama, deskripsi, harga, stok, kategori_id, gambar_url)
                flash(f'Produk "{nama}" berhasil diupdate.', 'success')
                return redirect(url_for('admin_produk_list'))
        except (ValueError, KeyError) as e:
            flash(f'Input tidak valid: {e}', 'danger')

    kategori = db.get_all_kategori()
    return render_template('admin_produk_form.html', produk=produk, kategori=kategori, mode='Edit')


@app.route('/admin/produk/hapus/<int:produk_id>', methods=['POST'])
@admin_required
def admin_produk_hapus(produk_id):
    try:
        db.delete_produk(produk_id)
        flash('Produk berhasil dihapus.', 'success')
    except Exception as e:
        flash(f'Gagal menghapus produk: {e}', 'danger')
    return redirect(url_for('admin_produk_list'))


# =============================================================================
# ADMIN — PELANGGAN
# =============================================================================
@app.route('/admin/pelanggan')
@admin_required
def admin_pelanggan_list():
    search = request.args.get('search', '').strip()
    pelanggan_list = db.get_all_pelanggan(search=search or None)
    return render_template('admin_pelanggan_list.html', pelanggan_list=pelanggan_list, search=search)


@app.route('/admin/pelanggan/tambah', methods=['GET', 'POST'])
@admin_required
def admin_pelanggan_tambah():
    if request.method == 'POST':
        nama    = request.form.get('nama', '').strip()
        email   = request.form.get('email', '').strip()
        telepon = request.form.get('telepon', '').strip()
        alamat  = request.form.get('alamat', '').strip()
        if not nama:
            flash('Nama pelanggan wajib diisi.', 'danger')
        else:
            db.create_pelanggan(nama, email, telepon, alamat)
            flash(f'Pelanggan "{nama}" berhasil ditambahkan.', 'success')
            return redirect(url_for('admin_pelanggan_list'))
    return render_template('admin_pelanggan_form.html', pelanggan=None, mode='Tambah')


@app.route('/admin/pelanggan/edit/<int:pelanggan_id>', methods=['GET', 'POST'])
@admin_required
def admin_pelanggan_edit(pelanggan_id):
    pelanggan = db.get_pelanggan_by_id(pelanggan_id)
    if not pelanggan:
        abort(404)

    if request.method == 'POST':
        nama    = request.form.get('nama', '').strip()
        email   = request.form.get('email', '').strip()
        telepon = request.form.get('telepon', '').strip()
        alamat  = request.form.get('alamat', '').strip()
        if not nama:
            flash('Nama pelanggan wajib diisi.', 'danger')
        else:
            db.update_pelanggan(pelanggan_id, nama, email, telepon, alamat)
            flash(f'Data "{nama}" berhasil diupdate.', 'success')
            return redirect(url_for('admin_pelanggan_list'))

    return render_template('admin_pelanggan_form.html', pelanggan=pelanggan, mode='Edit')


@app.route('/admin/pelanggan/hapus/<int:pelanggan_id>', methods=['POST'])
@admin_required
def admin_pelanggan_hapus(pelanggan_id):
    try:
        db.delete_pelanggan(pelanggan_id)
        flash('Pelanggan berhasil dihapus.', 'success')
    except Exception as e:
        flash(f'Gagal menghapus pelanggan: {e}', 'danger')
    return redirect(url_for('admin_pelanggan_list'))


# =============================================================================
# ADMIN — PESANAN
# =============================================================================
@app.route('/admin/pesanan')
@admin_required
def admin_pesanan_list():
    status    = request.args.get('status', '').strip()
    tgl_mulai = request.args.get('tgl_mulai', '').strip()
    tgl_akhir = request.args.get('tgl_akhir', '').strip()
    search    = request.args.get('search', '').strip()

    pesanan_list = db.get_all_pesanan(
        status=status or None,
        tgl_mulai=tgl_mulai or None,
        tgl_akhir=tgl_akhir or None,
        search=search or None,
    )
    return render_template(
        'admin_pesanan_list.html',
        pesanan_list=pesanan_list,
        status=status, tgl_mulai=tgl_mulai, tgl_akhir=tgl_akhir, search=search,
    )


@app.route('/admin/pesanan/tambah', methods=['GET', 'POST'])
@admin_required
def admin_pesanan_tambah():
    if request.method == 'POST':
        try:
            pelanggan_id = int(request.form['pelanggan_id'])
            catatan      = request.form.get('catatan', '').strip()
            produk_ids   = request.form.getlist('produk_id[]')
            qtys         = request.form.getlist('qty[]')

            items = []
            for pid, q in zip(produk_ids, qtys):
                if pid and q and int(q) > 0:
                    items.append({'produk_id': int(pid), 'qty': int(q)})

            if not items:
                flash('Pesanan harus minimal berisi 1 item.', 'danger')
            else:
                pesanan_id, err = db.create_pesanan(pelanggan_id, items, catatan)
                if err:
                    flash(f'Gagal membuat pesanan: {err}', 'danger')
                else:
                    flash(f'Pesanan #{pesanan_id} berhasil dibuat.', 'success')
                    return redirect(url_for('admin_pesanan_detail', pesanan_id=pesanan_id))
        except (ValueError, KeyError) as e:
            flash(f'Input tidak valid: {e}', 'danger')

    pelanggan = db.get_all_pelanggan()
    produk    = [p for p in db.get_all_produk() if p['stok'] > 0]
    return render_template('admin_pesanan_form.html', pelanggan_list=pelanggan, produk_list=produk)


@app.route('/admin/pesanan/detail/<int:pesanan_id>')
@admin_required
def admin_pesanan_detail(pesanan_id):
    pesanan = db.get_pesanan_by_id(pesanan_id)
    if not pesanan:
        abort(404)
    detail = db.get_detail_pesanan(pesanan_id)
    return render_template('admin_pesanan_detail.html', pesanan=pesanan, detail=detail)


@app.route('/admin/pesanan/status/<int:pesanan_id>', methods=['POST'])
@admin_required
def admin_pesanan_update_status(pesanan_id):
    status_baru = request.form.get('status', '').strip()
    ok, err = db.update_status_pesanan(pesanan_id, status_baru)
    if ok:
        flash(f'Status pesanan #{pesanan_id} diubah ke "{status_baru}".', 'success')
    else:
        flash(f'Gagal update status: {err}', 'danger')
    return redirect(url_for('admin_pesanan_detail', pesanan_id=pesanan_id))


# =============================================================================
# ADMIN — LAPORAN
# =============================================================================
@app.route('/admin/laporan')
@admin_required
def admin_laporan():
    tgl_mulai = request.args.get('tgl_mulai', '').strip() or None
    tgl_akhir = request.args.get('tgl_akhir', '').strip() or None
    data = db.get_laporan_penjualan(tgl_mulai=tgl_mulai, tgl_akhir=tgl_akhir)
    return render_template(
        'admin_laporan.html',
        data=data,
        tgl_mulai=tgl_mulai or '',
        tgl_akhir=tgl_akhir or '',
    )


# =============================================================================
# ERROR HANDLERS
# =============================================================================
@app.errorhandler(404)
def page_not_found(e):
    # Pilih template error berdasarkan path
    if request.path.startswith('/admin'):
        return render_template('admin_error.html', code=404, msg='Halaman tidak ditemukan'), 404
    return render_template('shop_index.html', produk_list=[], selected_kategori_nama='404 - Halaman tidak ditemukan'), 404


@app.errorhandler(500)
def server_error(e):
    if request.path.startswith('/admin'):
        return render_template('admin_error.html', code=500, msg='Terjadi kesalahan server'), 500
    return render_template('shop_index.html', produk_list=[], selected_kategori_nama='Error 500'), 500


# =============================================================================
# TEMPLATES (inline) — semua HTML disatukan di sini agar hanya butuh 2 file
# =============================================================================
TEMPLATES = {
    "admin_base.html": r"""<!DOCTYPE html>
<html lang="id">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{% block title %}Admin{% endblock %} - TokoKu Dashboard</title>
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.2/dist/css/bootstrap.min.css" rel="stylesheet">
    <link href="https://cdn.jsdelivr.net/npm/bootstrap-icons@1.11.1/font/bootstrap-icons.css" rel="stylesheet">
    <link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&display=swap" rel="stylesheet">
    <style>
        :root {
            /* Identitas brand TokoKu — selaras dengan storefront */
            --primary:    #00aa5b;
            --primary-d:  #008c4a;
            --primary-dd: #006e3a;
            --primary-l:  #e6f7ef;
            --primary-ll: #f0fdf4;
            --accent:     #ff5722;
            --accent-d:   #e64a19;
            --accent-l:   #fff3e0;

            /* Neutral */
            --bg:         #f7f9f8;
            --card:       #ffffff;
            --text:       #0f172a;
            --text-2:     #334155;
            --muted:      #64748b;
            --muted-l:    #94a3b8;
            --border:     #e2e8f0;
            --border-l:   #f1f5f9;

            /* Semantic */
            --success:    #16a34a;
            --warning:    #f59e0b;
            --danger:     #dc2626;
            --info:       #0284c7;

            /* Shadows (subtle, premium) */
            --shadow-sm:  0 1px 2px rgba(15, 23, 42, 0.04);
            --shadow:     0 4px 16px -2px rgba(15, 23, 42, 0.06);
            --shadow-lg:  0 8px 32px -4px rgba(15, 23, 42, 0.08);
            --shadow-xl:  0 20px 60px -10px rgba(0, 170, 91, 0.15);

            --radius-sm:  6px;
            --radius:     10px;
            --radius-lg:  16px;
            --radius-xl:  20px;
        }
        * { box-sizing: border-box; }
        html, body { margin: 0; padding: 0; }
        body {
            font-family: 'Plus Jakarta Sans', -apple-system, "Segoe UI", Roboto, sans-serif;
            background: var(--bg);
            color: var(--text);
            font-size: 14px;
            line-height: 1.5;
            -webkit-font-smoothing: antialiased;
        }
        a { text-decoration: none; color: inherit; }

        /* === LAYOUT === */
        .app-wrapper { display: flex; min-height: 100vh; }

        /* === SIDEBAR === */
        .sidebar {
            width: 260px;
            background: linear-gradient(180deg, #006e3a 0%, #004d28 100%);
            color: white;
            position: fixed;
            height: 100vh;
            overflow-y: auto;
            display: flex;
            flex-direction: column;
            z-index: 100;
            box-shadow: 4px 0 24px rgba(0, 0, 0, 0.08);
        }
        .sidebar::-webkit-scrollbar { width: 6px; }
        .sidebar::-webkit-scrollbar-thumb { background: rgba(255,255,255,0.2); border-radius: 3px; }

        .sidebar-brand {
            padding: 24px 24px 20px;
            display: flex;
            align-items: center;
            gap: 12px;
            border-bottom: 1px solid rgba(255,255,255,0.08);
        }
        .sidebar-brand-icon {
            width: 40px; height: 40px;
            background: white;
            color: var(--primary);
            border-radius: 12px;
            display: flex; align-items: center; justify-content: center;
            font-size: 20px;
            box-shadow: 0 4px 12px rgba(0, 170, 91, 0.3);
        }
        .sidebar-brand-text { display: flex; flex-direction: column; line-height: 1.1; }
        .sidebar-brand-text small {
            color: rgba(255,255,255,0.55);
            font-size: 10px;
            text-transform: uppercase;
            letter-spacing: 1.5px;
            font-weight: 600;
        }
        .sidebar-brand-text strong {
            font-size: 19px;
            font-weight: 800;
            letter-spacing: -0.4px;
            color: white;
        }

        .sidebar-section {
            padding: 20px 24px 8px;
            color: rgba(255,255,255,0.4);
            font-size: 10px;
            text-transform: uppercase;
            letter-spacing: 1.5px;
            font-weight: 700;
        }

        .sidebar-menu { list-style: none; padding: 0 12px; margin: 0; }
        .sidebar-menu li { margin-bottom: 2px; }
        .sidebar-menu li a {
            display: flex; align-items: center; gap: 12px;
            padding: 10px 14px;
            color: rgba(255,255,255,0.7);
            border-radius: var(--radius);
            font-size: 13px;
            font-weight: 500;
            transition: all 0.2s ease;
            position: relative;
        }
        .sidebar-menu li a:hover {
            background: rgba(255,255,255,0.08);
            color: white;
            transform: translateX(2px);
        }
        .sidebar-menu li a.active {
            background: var(--primary);
            color: white;
            box-shadow: 0 4px 12px rgba(0, 170, 91, 0.4);
        }
        .sidebar-menu li a.active::before {
            content: '';
            position: absolute;
            left: -12px; top: 50%;
            transform: translateY(-50%);
            width: 4px; height: 24px;
            background: white;
            border-radius: 0 4px 4px 0;
        }
        .sidebar-menu i {
            font-size: 18px;
            width: 22px;
            text-align: center;
        }
        .sidebar-menu .badge-count {
            margin-left: auto;
            background: var(--accent);
            color: white;
            font-size: 10px;
            font-weight: 700;
            padding: 2px 7px;
            border-radius: 10px;
            min-width: 20px;
            text-align: center;
        }

        .sidebar-footer {
            margin-top: auto;
            padding: 20px;
            border-top: 1px solid rgba(255,255,255,0.08);
        }
        .sidebar-footer-card {
            background: rgba(255,255,255,0.06);
            border: 1px solid rgba(255,255,255,0.08);
            border-radius: var(--radius);
            padding: 14px;
            text-align: center;
        }
        .sidebar-footer-card p {
            color: rgba(255,255,255,0.7);
            font-size: 11px;
            margin: 0 0 10px;
        }
        .sidebar-footer-card a {
            display: inline-flex; align-items: center; gap: 6px;
            background: var(--accent);
            color: white;
            padding: 6px 14px;
            border-radius: 6px;
            font-size: 11px;
            font-weight: 600;
        }

        /* === MAIN CONTENT === */
        .main-content {
            flex: 1;
            margin-left: 260px;
            padding: 24px 32px;
            min-width: 0;
        }

        /* === TOPBAR === */
        .topbar {
            background: var(--card);
            padding: 16px 24px;
            border-radius: var(--radius-lg);
            margin-bottom: 24px;
            box-shadow: var(--shadow-sm);
            border: 1px solid var(--border-l);
            display: flex;
            justify-content: space-between;
            align-items: center;
            gap: 16px;
        }
        .topbar-title h1 {
            margin: 0;
            font-size: 22px;
            font-weight: 800;
            letter-spacing: -0.5px;
        }
        .topbar-title p {
            margin: 2px 0 0;
            font-size: 12px;
            color: var(--muted);
        }
        .topbar-actions { display: flex; align-items: center; gap: 12px; }
        .topbar-action-icon {
            width: 38px; height: 38px;
            background: var(--border-l);
            border-radius: var(--radius);
            display: flex; align-items: center; justify-content: center;
            color: var(--text-2);
            cursor: pointer;
            transition: all 0.2s;
            position: relative;
        }
        .topbar-action-icon:hover { background: var(--primary-l); color: var(--primary); }
        .topbar-action-icon .dot {
            position: absolute;
            top: 8px; right: 8px;
            width: 8px; height: 8px;
            background: var(--accent);
            border-radius: 50%;
            border: 2px solid white;
        }

        .user-chip {
            display: flex;
            align-items: center;
            gap: 10px;
            padding: 6px 14px 6px 6px;
            background: var(--border-l);
            border-radius: 24px;
            cursor: pointer;
            transition: background 0.2s;
        }
        .user-chip:hover { background: var(--primary-l); }
        .user-avatar {
            width: 32px; height: 32px;
            border-radius: 50%;
            background: linear-gradient(135deg, var(--primary), var(--primary-dd));
            color: white;
            display: flex; align-items: center; justify-content: center;
            font-weight: 700;
            font-size: 13px;
        }
        .user-chip .user-name {
            font-weight: 600;
            font-size: 13px;
            color: var(--text);
        }

        /* === CARDS === */
        .card-custom {
            background: var(--card);
            border-radius: var(--radius-lg);
            padding: 24px;
            box-shadow: var(--shadow-sm);
            border: 1px solid var(--border-l);
            transition: box-shadow 0.2s ease;
        }
        .card-custom:hover { box-shadow: var(--shadow); }

        .card-header-custom {
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 18px;
            padding-bottom: 14px;
            border-bottom: 1px solid var(--border-l);
        }
        .card-header-custom h5 {
            margin: 0;
            font-weight: 700;
            font-size: 16px;
            letter-spacing: -0.3px;
        }
        .card-header-custom h5 i { color: var(--primary); margin-right: 6px; }

        /* === STAT CARDS === */
        .stat-card {
            background: var(--card);
            border-radius: var(--radius-lg);
            padding: 20px;
            box-shadow: var(--shadow-sm);
            border: 1px solid var(--border-l);
            position: relative;
            overflow: hidden;
            transition: all 0.25s ease;
        }
        .stat-card:hover {
            transform: translateY(-2px);
            box-shadow: var(--shadow);
            border-color: var(--primary-l);
        }
        .stat-card::before {
            content: '';
            position: absolute;
            top: 0; right: 0;
            width: 100px; height: 100px;
            background: var(--gradient-bg, linear-gradient(135deg, var(--primary-l), transparent));
            border-radius: 50%;
            transform: translate(40px, -40px);
            opacity: 0.5;
            transition: transform 0.4s;
        }
        .stat-card:hover::before { transform: translate(30px, -50px) scale(1.2); }
        .stat-icon {
            width: 44px; height: 44px;
            border-radius: var(--radius);
            display: flex; align-items: center; justify-content: center;
            font-size: 22px;
            margin-bottom: 12px;
            position: relative;
            z-index: 1;
        }
        .stat-icon.green  { background: var(--primary-l); color: var(--primary); }
        .stat-icon.orange { background: #ffedd5; color: #c2410c; }
        .stat-icon.blue   { background: #dbeafe; color: #1e40af; }
        .stat-icon.purple { background: #f3e8ff; color: #6b21a8; }
        .stat-icon.red    { background: #fee2e2; color: #991b1b; }
        .stat-icon.amber  { background: #fef3c7; color: #92400e; }
        .stat-icon.teal   { background: #ccfbf1; color: #0f766e; }

        .stat-label {
            color: var(--muted);
            font-size: 12px;
            margin: 0 0 4px;
            font-weight: 500;
            position: relative;
            z-index: 1;
        }
        .stat-value {
            font-size: 26px;
            font-weight: 800;
            margin: 0;
            letter-spacing: -0.8px;
            line-height: 1.1;
            position: relative;
            z-index: 1;
        }
        .stat-trend {
            margin-top: 8px;
            font-size: 11px;
            display: inline-flex;
            align-items: center;
            gap: 4px;
            padding: 3px 8px;
            border-radius: 12px;
            font-weight: 600;
            background: var(--primary-l);
            color: var(--primary);
        }
        .stat-trend.down { background: #fee2e2; color: var(--danger); }

        /* === TABLES === */
        .table-custom {
            width: 100%;
            border-collapse: separate;
            border-spacing: 0;
        }
        .table-custom thead th {
            background: var(--border-l);
            color: var(--muted);
            font-size: 11px;
            text-transform: uppercase;
            letter-spacing: 0.8px;
            padding: 12px 16px;
            text-align: left;
            font-weight: 700;
            border: none;
        }
        .table-custom thead th:first-child { border-radius: var(--radius) 0 0 var(--radius); }
        .table-custom thead th:last-child  { border-radius: 0 var(--radius) var(--radius) 0; }
        .table-custom tbody td {
            padding: 14px 16px;
            border-bottom: 1px solid var(--border-l);
            font-size: 13px;
            vertical-align: middle;
        }
        .table-custom tbody tr { transition: background 0.15s; }
        .table-custom tbody tr:hover { background: var(--primary-ll); }
        .table-custom tbody tr:last-child td { border-bottom: none; }

        /* === BADGES === */
        .badge-status {
            padding: 5px 12px;
            border-radius: 20px;
            font-size: 10px;
            font-weight: 700;
            text-transform: uppercase;
            letter-spacing: 0.6px;
            display: inline-flex;
            align-items: center;
            gap: 5px;
        }
        .badge-status::before {
            content: '';
            width: 6px; height: 6px;
            border-radius: 50%;
            background: currentColor;
        }
        .badge-pending    { background: #fef3c7; color: #92400e; }
        .badge-diproses   { background: #dbeafe; color: #1e40af; }
        .badge-dikirim    { background: #e0e7ff; color: #3730a3; }
        .badge-selesai    { background: var(--primary-l); color: var(--primary-dd); }
        .badge-dibatalkan { background: #fee2e2; color: #991b1b; }

        /* === BUTTONS === */
        .btn-primary-custom {
            background: var(--primary);
            color: white;
            border: none;
            padding: 9px 18px;
            border-radius: var(--radius);
            font-weight: 600;
            font-size: 13px;
            cursor: pointer;
            transition: all 0.2s;
            text-decoration: none;
            display: inline-flex;
            align-items: center;
            gap: 6px;
            box-shadow: 0 2px 8px rgba(0, 170, 91, 0.2);
        }
        .btn-primary-custom:hover {
            background: var(--primary-d);
            color: white;
            transform: translateY(-1px);
            box-shadow: 0 4px 12px rgba(0, 170, 91, 0.3);
        }
        .btn-primary-custom:active { transform: translateY(0); }
        .btn-accent {
            background: var(--accent);
            color: white;
            border: none;
            padding: 9px 18px;
            border-radius: var(--radius);
            font-weight: 600;
            font-size: 13px;
            cursor: pointer;
            display: inline-flex;
            align-items: center;
            gap: 6px;
            box-shadow: 0 2px 8px rgba(255, 87, 34, 0.25);
            transition: all 0.2s;
            text-decoration: none;
        }
        .btn-accent:hover {
            background: var(--accent-d);
            color: white;
            transform: translateY(-1px);
            box-shadow: 0 4px 12px rgba(255, 87, 34, 0.35);
        }
        .btn-sm-custom { padding: 6px 12px; font-size: 12px; border-radius: var(--radius-sm); }
        .btn-icon {
            width: 32px; height: 32px;
            padding: 0;
            justify-content: center;
        }
        .btn-ghost {
            background: var(--border-l);
            color: var(--text-2);
            border: none;
            padding: 9px 18px;
            border-radius: var(--radius);
            font-weight: 600;
            font-size: 13px;
            cursor: pointer;
            display: inline-flex;
            align-items: center;
            gap: 6px;
            transition: all 0.2s;
            text-decoration: none;
        }
        .btn-ghost:hover { background: var(--border); color: var(--text); }

        /* === FORMS === */
        .form-label-custom {
            font-weight: 600;
            font-size: 12px;
            margin-bottom: 6px;
            display: block;
            color: var(--text-2);
        }
        .form-label-custom .required { color: var(--danger); }
        .form-control-custom {
            width: 100%;
            padding: 10px 14px;
            border: 1.5px solid var(--border);
            border-radius: var(--radius);
            font-size: 13px;
            font-family: inherit;
            transition: all 0.15s;
            background: white;
        }
        .form-control-custom:focus {
            outline: none;
            border-color: var(--primary);
            box-shadow: 0 0 0 4px var(--primary-l);
        }
        .form-control-custom::placeholder { color: var(--muted-l); }

        /* === FLASH === */
        .flash {
            padding: 13px 18px;
            border-radius: var(--radius);
            margin-bottom: 16px;
            font-size: 13px;
            font-weight: 500;
            border: 1px solid;
            display: flex;
            align-items: center;
            gap: 10px;
            animation: slideDown 0.3s ease-out;
        }
        @keyframes slideDown {
            from { opacity: 0; transform: translateY(-8px); }
            to { opacity: 1; transform: translateY(0); }
        }
        .flash-success { background: #dcfce7; color: #166534; border-color: #86efac; }
        .flash-danger  { background: #fee2e2; color: #991b1b; border-color: #fca5a5; }
        .flash-warning { background: #fef3c7; color: #92400e; border-color: #fcd34d; }
        .flash-info    { background: #dbeafe; color: #1e40af; border-color: #93c5fd; }

        /* === LOGIN === */
        .login-bg {
            min-height: 100vh;
            background:
                radial-gradient(circle at 20% 30%, rgba(0,170,91,0.15) 0%, transparent 50%),
                radial-gradient(circle at 80% 70%, rgba(255,87,34,0.1) 0%, transparent 50%),
                linear-gradient(135deg, #006e3a 0%, #004d28 100%);
            display: flex;
            align-items: center;
            justify-content: center;
            padding: 20px;
            position: relative;
            overflow: hidden;
        }
        .login-bg::before, .login-bg::after {
            content: '';
            position: absolute;
            border-radius: 50%;
            background: rgba(255,255,255,0.04);
        }
        .login-bg::before { width: 400px; height: 400px; top: -100px; right: -100px; }
        .login-bg::after { width: 300px; height: 300px; bottom: -80px; left: -80px; }
        .login-card {
            background: white;
            padding: 40px 36px;
            border-radius: var(--radius-xl);
            width: 100%;
            max-width: 420px;
            box-shadow: var(--shadow-xl);
            position: relative;
            z-index: 1;
        }

        /* === FILTER STRIP === */
        .filter-strip {
            display: flex;
            gap: 12px;
            flex-wrap: wrap;
            align-items: end;
            margin-bottom: 0;
        }
        .filter-strip .filter-item label {
            font-size: 11px;
            font-weight: 600;
            color: var(--muted);
            text-transform: uppercase;
            letter-spacing: 0.5px;
            margin-bottom: 4px;
            display: block;
        }
        .filter-strip .filter-item .form-control-custom { width: 160px; }

        /* === SCROLLBAR === */
        ::-webkit-scrollbar { width: 8px; height: 8px; }
        ::-webkit-scrollbar-thumb { background: var(--border); border-radius: 4px; }
        ::-webkit-scrollbar-thumb:hover { background: var(--muted-l); }

        @media (max-width: 768px) {
            .sidebar { width: 70px; }
            .sidebar-brand-text, .sidebar-menu li a span, .sidebar-section, .sidebar-footer { display: none; }
            .main-content { margin-left: 70px; padding: 16px; }
        }
    </style>
</head>
<body>

{% if is_logged_in %}
<div class="app-wrapper">
    <aside class="sidebar">
        <div class="sidebar-brand">
            <div class="sidebar-brand-icon"><i class="bi bi-bag-fill"></i></div>
            <div class="sidebar-brand-text">
                <small>Admin Panel</small>
                <strong>TokoKu</strong>
            </div>
        </div>

        <div class="sidebar-section">Menu Utama</div>
        <ul class="sidebar-menu">
            {% set ep = request.endpoint or '' %}
            <li><a href="{{ url_for('admin_dashboard') }}" class="{% if ep == 'admin_dashboard' %}active{% endif %}">
                <i class="bi bi-grid-1x2-fill"></i><span>Dashboard</span>
            </a></li>
            <li><a href="{{ url_for('admin_produk_list') }}" class="{% if 'admin_produk' in ep %}active{% endif %}">
                <i class="bi bi-box-seam-fill"></i><span>Produk</span>
            </a></li>
            <li><a href="{{ url_for('admin_pelanggan_list') }}" class="{% if 'admin_pelanggan' in ep %}active{% endif %}">
                <i class="bi bi-people-fill"></i><span>Pelanggan</span>
            </a></li>
            <li><a href="{{ url_for('admin_pesanan_list') }}" class="{% if 'admin_pesanan' in ep %}active{% endif %}">
                <i class="bi bi-bag-check-fill"></i><span>Pesanan</span>
            </a></li>
            <li><a href="{{ url_for('admin_laporan') }}" class="{% if ep == 'admin_laporan' %}active{% endif %}">
                <i class="bi bi-graph-up-arrow"></i><span>Laporan</span>
            </a></li>
        </ul>

        <div class="sidebar-section">Lainnya</div>
        <ul class="sidebar-menu">
            <li><a href="{{ url_for('shop_index') }}" target="_blank">
                <i class="bi bi-shop-window"></i><span>Lihat Toko</span>
            </a></li>
            <li><a href="{{ url_for('admin_logout') }}">
                <i class="bi bi-box-arrow-right"></i><span>Logout</span>
            </a></li>
        </ul>

        <div class="sidebar-footer">
            <div class="sidebar-footer-card">
                <p>💡 Butuh bantuan?</p>
                <a href="#"><i class="bi bi-whatsapp"></i> Hubungi Support</a>
            </div>
        </div>
    </aside>

    <main class="main-content">
        <div class="topbar">
            <div class="topbar-title">
                <h1>{% block page_title %}{% endblock %}</h1>
                <p>{% block page_subtitle %}Selamat datang kembali di dashboard TokoKu{% endblock %}</p>
            </div>
            <div class="topbar-actions">
                <a href="{{ url_for('shop_index') }}" target="_blank" class="topbar-action-icon" title="Lihat toko">
                    <i class="bi bi-shop"></i>
                </a>
                <div class="topbar-action-icon" title="Notifikasi">
                    <i class="bi bi-bell"></i>
                    <span class="dot"></span>
                </div>
                <div class="user-chip">
                    <div class="user-avatar">{{ admin_nama[0]|upper }}</div>
                    <span class="user-name">{{ admin_nama }}</span>
                </div>
            </div>
        </div>

        {% with messages = get_flashed_messages(with_categories=true) %}
            {% for category, msg in messages %}
                <div class="flash flash-{{ category }}">
                    <i class="bi bi-{% if category == 'success' %}check-circle-fill{% elif category == 'danger' %}exclamation-triangle-fill{% elif category == 'warning' %}exclamation-circle-fill{% else %}info-circle-fill{% endif %}"></i>
                    <span>{{ msg }}</span>
                </div>
            {% endfor %}
        {% endwith %}

        {% block content %}{% endblock %}
    </main>
</div>
{% else %}
    {% with messages = get_flashed_messages(with_categories=true) %}
        {% if messages %}
            <div style="position: fixed; top: 20px; right: 20px; z-index: 9999; max-width: 400px;">
                {% for category, msg in messages %}
                    <div class="flash flash-{{ category }}">{{ msg }}</div>
                {% endfor %}
            </div>
        {% endif %}
    {% endwith %}
    {% block content_login %}{% endblock %}
{% endif %}

<script src="https://cdn.jsdelivr.net/npm/bootstrap@5.3.2/dist/js/bootstrap.bundle.min.js"></script>
{% block scripts %}{% endblock %}
</body>
</html>
""",

    "admin_dashboard.html": r"""{% extends "admin_base.html" %}
{% block title %}Dashboard{% endblock %}
{% block page_title %}Dashboard{% endblock %}
{% block page_subtitle %}Ringkasan performa toko Anda hari ini{% endblock %}

{% block content %}
<!-- Welcome banner -->
<div style="background: linear-gradient(135deg, #00aa5b 0%, #006e3a 100%); border-radius: var(--radius-lg); padding: 28px 32px; color: white; margin-bottom: 24px; position: relative; overflow: hidden;">
    <div style="position: absolute; right: -40px; top: -40px; width: 200px; height: 200px; background: rgba(255,255,255,0.08); border-radius: 50%;"></div>
    <div style="position: absolute; right: 40px; bottom: -60px; width: 140px; height: 140px; background: rgba(255,87,34,0.15); border-radius: 50%;"></div>
    <div style="position: relative;">
        <p style="margin: 0 0 6px; opacity: 0.85; font-size: 13px;">Halo, {{ admin_nama }} 👋</p>
        <h2 style="margin: 0 0 8px; font-weight: 800; letter-spacing: -0.6px;">Selamat datang di Dashboard TokoKu</h2>
        <p style="margin: 0; opacity: 0.9; font-size: 14px; max-width: 500px;">Pantau performa toko, kelola pesanan, dan analisa penjualan dari satu tempat.</p>
        <div style="margin-top: 16px; display: flex; gap: 10px; flex-wrap: wrap;">
            <a href="{{ url_for('admin_produk_tambah') }}" style="background: white; color: var(--primary-dd); padding: 8px 16px; border-radius: var(--radius); font-weight: 600; font-size: 13px; display: inline-flex; align-items: center; gap: 6px;">
                <i class="bi bi-plus-circle-fill"></i> Tambah Produk
            </a>
            <a href="{{ url_for('admin_pesanan_list') }}" style="background: rgba(255,255,255,0.15); color: white; padding: 8px 16px; border-radius: var(--radius); font-weight: 600; font-size: 13px; display: inline-flex; align-items: center; gap: 6px; backdrop-filter: blur(10px); border: 1px solid rgba(255,255,255,0.2);">
                <i class="bi bi-bag-check"></i> Kelola Pesanan
            </a>
        </div>
    </div>
</div>

<!-- KPI cards -->
<div class="row g-3 mb-4">
    <div class="col-md-3 col-sm-6">
        <div class="stat-card">
            <div class="stat-icon green"><i class="bi bi-currency-dollar"></i></div>
            <p class="stat-label">Pendapatan Hari Ini</p>
            <p class="stat-value">{{ stats.pendapatan_hari_ini|rupiah }}</p>
            <span class="stat-trend"><i class="bi bi-arrow-up-short"></i> Live</span>
        </div>
    </div>
    <div class="col-md-3 col-sm-6">
        <div class="stat-card">
            <div class="stat-icon orange"><i class="bi bi-bag-check-fill"></i></div>
            <p class="stat-label">Total Pesanan</p>
            <p class="stat-value">{{ stats.total_pesanan }}</p>
            <span class="stat-trend">{{ stats.pesanan_pending }} pending</span>
        </div>
    </div>
    <div class="col-md-3 col-sm-6">
        <div class="stat-card">
            <div class="stat-icon blue"><i class="bi bi-box-seam-fill"></i></div>
            <p class="stat-label">Total Produk</p>
            <p class="stat-value">{{ stats.total_produk }}</p>
            {% if stats.stok_menipis > 0 %}
            <span class="stat-trend down"><i class="bi bi-exclamation-triangle-fill"></i> {{ stats.stok_menipis }} stok menipis</span>
            {% else %}
            <span class="stat-trend"><i class="bi bi-check-circle-fill"></i> Stok aman</span>
            {% endif %}
        </div>
    </div>
    <div class="col-md-3 col-sm-6">
        <div class="stat-card">
            <div class="stat-icon purple"><i class="bi bi-people-fill"></i></div>
            <p class="stat-label">Total Pelanggan</p>
            <p class="stat-value">{{ stats.total_pelanggan }}</p>
            <span class="stat-trend">Akumulatif</span>
        </div>
    </div>
</div>

<div class="row g-3">
    <!-- Sales chart -->
    <div class="col-lg-8">
        <div class="card-custom">
            <div class="card-header-custom">
                <h5><i class="bi bi-graph-up-arrow"></i> Penjualan 7 Hari Terakhir</h5>
                <span style="background: var(--primary-l); color: var(--primary-dd); padding: 4px 12px; border-radius: 20px; font-size: 11px; font-weight: 700;">
                    <i class="bi bi-calendar-week"></i> Mingguan
                </span>
            </div>
            <div style="height: 260px; position: relative;">
                <canvas id="salesChart"></canvas>
            </div>
        </div>
    </div>

    <!-- Top products -->
    <div class="col-lg-4">
        <div class="card-custom">
            <div class="card-header-custom">
                <h5><i class="bi bi-trophy-fill" style="color: var(--accent) !important;"></i> Produk Terlaris</h5>
            </div>
            {% if top_produk %}
                {% for p in top_produk %}
                <div style="display: flex; align-items: center; gap: 12px; padding: 10px 0; {% if not loop.last %}border-bottom: 1px solid var(--border-l);{% endif %}">
                    <div style="width: 28px; height: 28px; background: {% if loop.index == 1 %}#fef3c7{% elif loop.index == 2 %}#e2e8f0{% elif loop.index == 3 %}#ffedd5{% else %}var(--border-l){% endif %}; color: {% if loop.index == 1 %}#92400e{% elif loop.index == 2 %}#475569{% elif loop.index == 3 %}#c2410c{% else %}var(--muted){% endif %}; border-radius: 8px; display: flex; align-items: center; justify-content: center; font-weight: 800; font-size: 12px; flex-shrink: 0;">
                        {% if loop.index == 1 %}🥇{% elif loop.index == 2 %}🥈{% elif loop.index == 3 %}🥉{% else %}{{ loop.index }}{% endif %}
                    </div>
                    <div style="width: 36px; height: 36px; background: var(--border-l); border-radius: 8px; overflow: hidden; flex-shrink: 0;">
                        {% if p.gambar_url %}
                            <img src="{{ p.gambar_url }}" style="width: 100%; height: 100%; object-fit: cover;" onerror="this.style.display='none'">
                        {% else %}
                            <div style="width: 100%; height: 100%; display: flex; align-items: center; justify-content: center; color: var(--muted);"><i class="bi bi-box"></i></div>
                        {% endif %}
                    </div>
                    <div style="flex: 1; min-width: 0;">
                        <p style="margin: 0; font-weight: 600; font-size: 13px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;">{{ p.nama }}</p>
                        <p style="margin: 2px 0 0; font-size: 11px; color: var(--muted);">{{ p.total_terjual }} terjual · {{ p.total_pendapatan|rupiah }}</p>
                    </div>
                </div>
                {% endfor %}
            {% else %}
                <p style="text-align: center; color: var(--muted); padding: 32px 0; font-size: 13px;">
                    <i class="bi bi-inbox" style="font-size: 32px; display: block; margin-bottom: 8px;"></i>
                    Belum ada penjualan
                </p>
            {% endif %}
        </div>
    </div>
</div>

<!-- Recent orders -->
<div class="card-custom" style="margin-top: 16px;">
    <div class="card-header-custom">
        <h5><i class="bi bi-clock-history"></i> Pesanan Terbaru</h5>
        <a href="{{ url_for('admin_pesanan_list') }}" style="font-size: 12px; color: var(--primary); font-weight: 600;">
            Lihat Semua <i class="bi bi-arrow-right"></i>
        </a>
    </div>

    {% if pesanan_terbaru %}
        <table class="table-custom">
            <thead>
                <tr>
                    <th>ID Pesanan</th><th>Pelanggan</th><th>Tanggal</th><th>Total</th><th>Status</th><th>Aksi</th>
                </tr>
            </thead>
            <tbody>
                {% for p in pesanan_terbaru %}
                <tr>
                    <td><strong style="color: var(--primary-dd);">#{{ p.id }}</strong></td>
                    <td>
                        <div style="display: flex; align-items: center; gap: 10px;">
                            <div style="width: 32px; height: 32px; border-radius: 50%; background: var(--primary-l); color: var(--primary-dd); display: flex; align-items: center; justify-content: center; font-weight: 700; font-size: 12px;">{{ p.pelanggan_nama[0]|upper }}</div>
                            <span>{{ p.pelanggan_nama }}</span>
                        </div>
                    </td>
                    <td style="color: var(--muted);">{{ p.tanggal|tgl_id }}</td>
                    <td><strong>{{ p.total|rupiah }}</strong></td>
                    <td><span class="badge-status badge-{{ p.status }}">{{ p.status }}</span></td>
                    <td><a href="{{ url_for('admin_pesanan_detail', pesanan_id=p.id) }}" class="btn-primary-custom btn-sm-custom"><i class="bi bi-eye"></i> Detail</a></td>
                </tr>
                {% endfor %}
            </tbody>
        </table>
    {% else %}
        <p style="text-align: center; color: var(--muted); padding: 40px 0;">
            <i class="bi bi-inbox" style="font-size: 48px; display: block; margin-bottom: 12px;"></i>
            Belum ada pesanan
        </p>
    {% endif %}
</div>
{% endblock %}

{% block scripts %}
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js"></script>
<script>
const ctx = document.getElementById('salesChart').getContext('2d');
const gradient = ctx.createLinearGradient(0, 0, 0, 260);
gradient.addColorStop(0, 'rgba(0, 170, 91, 0.25)');
gradient.addColorStop(1, 'rgba(0, 170, 91, 0)');

new Chart(ctx, {
    type: 'line',
    data: {
        labels: {{ sales_chart|map(attribute='tgl')|list|tojson }},
        datasets: [{
            label: 'Penjualan',
            data: {{ sales_chart|map(attribute='total')|list|tojson }},
            borderColor: '#00aa5b',
            backgroundColor: gradient,
            borderWidth: 3,
            tension: 0.35,
            fill: true,
            pointBackgroundColor: '#00aa5b',
            pointBorderColor: 'white',
            pointBorderWidth: 2,
            pointRadius: 5,
            pointHoverRadius: 7,
        }]
    },
    options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
            legend: { display: false },
            tooltip: {
                backgroundColor: '#0f172a',
                padding: 12,
                borderRadius: 8,
                titleFont: { weight: 700 },
                bodyFont: { size: 13 },
                callbacks: {
                    label: (ctx) => 'Rp ' + ctx.parsed.y.toLocaleString('id-ID')
                }
            }
        },
        scales: {
            x: {
                grid: { display: false },
                ticks: { color: '#64748b', font: { size: 11 } }
            },
            y: {
                beginAtZero: true,
                grid: { color: '#f1f5f9' },
                ticks: {
                    color: '#64748b',
                    font: { size: 11 },
                    callback: (v) => 'Rp ' + (v >= 1000 ? (v/1000).toFixed(0) + 'k' : v)
                }
            }
        }
    }
});
</script>
{% endblock %}
""",

    "admin_error.html": r"""{% extends "admin_base.html" %}
{% block title %}Error {{ code }}{% endblock %}
{% block page_title %}Error {{ code }}{% endblock %}
{% block page_subtitle %}Terjadi kesalahan{% endblock %}

{% block content %}
<div class="card-custom" style="text-align: center; padding: 80px 24px;">
    <div style="font-size: 120px; font-weight: 800; background: linear-gradient(135deg, var(--primary), var(--accent)); -webkit-background-clip: text; -webkit-text-fill-color: transparent; line-height: 1; margin-bottom: 16px; letter-spacing: -4px;">{{ code }}</div>
    <h3 style="font-weight: 700; margin-bottom: 8px;">{{ msg }}</h3>
    <p style="color: var(--muted); margin-bottom: 24px; max-width: 400px; margin-left: auto; margin-right: auto;">Maaf, halaman yang Anda cari tidak dapat ditemukan atau terjadi kesalahan saat memproses permintaan.</p>
    <a href="{{ url_for('admin_dashboard') }}" class="btn-accent"><i class="bi bi-house-fill"></i> Kembali ke Dashboard</a>
</div>
{% endblock %}
""",

    "admin_laporan.html": r"""{% extends "admin_base.html" %}
{% block title %}Laporan Penjualan{% endblock %}
{% block page_title %}Laporan Penjualan{% endblock %}
{% block page_subtitle %}Analisa performa penjualan toko Anda{% endblock %}

{% block content %}
<!-- Filter -->
<div class="card-custom" style="margin-bottom: 16px;">
    <form method="GET" style="display: flex; gap: 12px; align-items: end; flex-wrap: wrap;">
        <div>
            <label class="form-label-custom">Dari Tanggal</label>
            <input type="date" name="tgl_mulai" value="{{ tgl_mulai }}" class="form-control-custom" style="width: 180px;">
        </div>
        <div>
            <label class="form-label-custom">Sampai Tanggal</label>
            <input type="date" name="tgl_akhir" value="{{ tgl_akhir }}" class="form-control-custom" style="width: 180px;">
        </div>
        <button type="submit" class="btn-primary-custom"><i class="bi bi-funnel-fill"></i> Tampilkan</button>
        {% if tgl_mulai or tgl_akhir %}
        <a href="{{ url_for('admin_laporan') }}" class="btn-ghost"><i class="bi bi-x-circle"></i> Reset</a>
        {% endif %}
        <button type="button" onclick="window.print()" class="btn-accent" style="margin-left: auto;"><i class="bi bi-printer-fill"></i> Cetak Laporan</button>
    </form>
</div>

<!-- KPI summary -->
<div class="row g-3 mb-3">
    <div class="col-md-4">
        <div class="stat-card">
            <div class="stat-icon orange"><i class="bi bi-receipt"></i></div>
            <p class="stat-label">Jumlah Pesanan</p>
            <p class="stat-value">{{ data.ringkasan.jumlah_pesanan }}</p>
            <span class="stat-trend">Tidak termasuk dibatalkan</span>
        </div>
    </div>
    <div class="col-md-4">
        <div class="stat-card">
            <div class="stat-icon green"><i class="bi bi-cash-stack"></i></div>
            <p class="stat-label">Total Pendapatan</p>
            <p class="stat-value">{{ data.ringkasan.total_pendapatan|rupiah }}</p>
            <span class="stat-trend"><i class="bi bi-arrow-up-short"></i> Total</span>
        </div>
    </div>
    <div class="col-md-4">
        <div class="stat-card">
            <div class="stat-icon purple"><i class="bi bi-calculator"></i></div>
            <p class="stat-label">Rata-rata per Pesanan</p>
            <p class="stat-value">{{ data.ringkasan.rata_rata|rupiah }}</p>
            <span class="stat-trend">AOV</span>
        </div>
    </div>
</div>

<div class="row g-3">
    <div class="col-md-7">
        <div class="card-custom">
            <div class="card-header-custom">
                <h5><i class="bi bi-list-ul"></i> Daftar Pesanan</h5>
                <span style="color: var(--muted); font-size: 12px;">{{ data.daftar|length }} pesanan</span>
            </div>
            {% if data.daftar %}
            <div style="overflow-x: auto; max-height: 500px;">
                <table class="table-custom">
                    <thead><tr><th>ID</th><th>Pelanggan</th><th>Tanggal</th><th>Status</th><th>Total</th></tr></thead>
                    <tbody>
                        {% for p in data.daftar %}
                        <tr>
                            <td><strong style="color: var(--primary-dd);">#{{ p.id }}</strong></td>
                            <td>{{ p.pelanggan_nama }}</td>
                            <td style="color: var(--muted); font-size: 12px;">{{ p.tanggal|tgl_id }}</td>
                            <td><span class="badge-status badge-{{ p.status }}">{{ p.status }}</span></td>
                            <td><strong style="color: var(--accent-d);">{{ p.total|rupiah }}</strong></td>
                        </tr>
                        {% endfor %}
                    </tbody>
                </table>
            </div>
            {% else %}
                <p style="text-align: center; color: var(--muted); padding: 40px 0;">
                    <i class="bi bi-inbox" style="font-size: 36px; display: block; margin-bottom: 8px;"></i>
                    Tidak ada data dalam periode ini
                </p>
            {% endif %}
        </div>
    </div>

    <div class="col-md-5">
        <div class="card-custom">
            <div class="card-header-custom">
                <h5><i class="bi bi-trophy-fill" style="color: var(--accent) !important;"></i> Top 10 Terlaris</h5>
            </div>
            {% if data.terlaris %}
                {% for t in data.terlaris %}
                <div style="display: flex; align-items: center; gap: 12px; padding: 10px 0; {% if not loop.last %}border-bottom: 1px solid var(--border-l);{% endif %}">
                    <div style="width: 32px; height: 32px; background: {% if loop.index <= 3 %}var(--accent-l){% else %}var(--border-l){% endif %}; color: {% if loop.index <= 3 %}var(--accent-d){% else %}var(--muted){% endif %}; border-radius: 8px; display: flex; align-items: center; justify-content: center; font-weight: 800; font-size: 13px;">
                        {% if loop.index == 1 %}🥇{% elif loop.index == 2 %}🥈{% elif loop.index == 3 %}🥉{% else %}{{ loop.index }}{% endif %}
                    </div>
                    <div style="flex: 1; min-width: 0;">
                        <p style="margin: 0; font-weight: 600; font-size: 13px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;">{{ t.nama }}</p>
                        <p style="margin: 2px 0 0; font-size: 11px; color: var(--muted);">{{ t.total_terjual }} terjual</p>
                    </div>
                    <div style="text-align: right;">
                        <strong style="font-size: 13px; color: var(--primary-dd);">{{ t.total_pendapatan|rupiah }}</strong>
                    </div>
                </div>
                {% endfor %}
            {% else %}
                <p style="text-align: center; color: var(--muted); padding: 32px 0;">
                    <i class="bi bi-bar-chart" style="font-size: 36px; display: block; margin-bottom: 8px;"></i>
                    Belum ada penjualan
                </p>
            {% endif %}
        </div>
    </div>
</div>

<div style="margin-top: 16px; padding: 12px; background: var(--primary-ll); border-radius: var(--radius); text-align: center; font-size: 12px; color: var(--muted);">
    <i class="bi bi-info-circle"></i> Laporan tidak menghitung pesanan dengan status "dibatalkan"
</div>
{% endblock %}
""",

    "admin_login.html": r"""{% extends "admin_base.html" %}
{% block title %}Login Admin{% endblock %}

{% block content_login %}
<div class="login-bg">
    <div class="login-card">
        <div style="text-align: center; margin-bottom: 32px;">
            <div style="width: 72px; height: 72px; background: linear-gradient(135deg, #00aa5b 0%, #006e3a 100%);
                        border-radius: 20px; display: inline-flex; align-items: center; justify-content: center;
                        color: white; font-size: 32px; margin-bottom: 18px;
                        box-shadow: 0 8px 24px rgba(0, 170, 91, 0.3);">
                <i class="bi bi-bag-fill"></i>
            </div>
            <h2 style="margin: 0; font-weight: 800; letter-spacing: -0.5px; font-size: 26px;">TokoKu</h2>
            <p style="color: var(--muted); margin: 6px 0 0; font-size: 13px;">Admin Dashboard — Masuk untuk mengelola toko</p>
        </div>

        <form method="POST">
            <div style="margin-bottom: 16px;">
                <label class="form-label-custom">Username <span class="required">*</span></label>
                <div style="position: relative;">
                    <i class="bi bi-person" style="position: absolute; left: 14px; top: 50%; transform: translateY(-50%); color: var(--muted);"></i>
                    <input type="text" name="username" class="form-control-custom" style="padding-left: 40px;" required autofocus placeholder="masukkan username">
                </div>
            </div>
            <div style="margin-bottom: 24px;">
                <label class="form-label-custom">Password <span class="required">*</span></label>
                <div style="position: relative;">
                    <i class="bi bi-lock" style="position: absolute; left: 14px; top: 50%; transform: translateY(-50%); color: var(--muted);"></i>
                    <input type="password" name="password" class="form-control-custom" style="padding-left: 40px;" required placeholder="masukkan password">
                </div>
            </div>
            <button type="submit" class="btn-primary-custom" style="width: 100%; justify-content: center; padding: 12px;">
                <i class="bi bi-box-arrow-in-right"></i> Masuk ke Dashboard
            </button>
        </form>

        <div style="margin-top: 24px; padding: 14px; background: var(--primary-ll); border-radius: var(--radius);
                    border-left: 3px solid var(--primary); font-size: 12px; color: var(--text-2);">
            <strong style="color: var(--primary-dd);">🔑 Demo:</strong> username <code style="background: white; padding: 2px 6px; border-radius: 4px; color: var(--primary-dd);">admin</code> / password <code style="background: white; padding: 2px 6px; border-radius: 4px; color: var(--primary-dd);">admin123</code>
        </div>

        <div style="margin-top: 20px; text-align: center;">
            <a href="{{ url_for('shop_index') }}" style="color: var(--muted); font-size: 13px;">
                <i class="bi bi-arrow-left"></i> Kembali ke Toko
            </a>
        </div>
    </div>
</div>
{% endblock %}
""",

    "admin_pelanggan_form.html": r"""{% extends "admin_base.html" %}
{% block title %}{{ mode }} Pelanggan{% endblock %}
{% block page_title %}{{ mode }} Pelanggan{% endblock %}
{% block page_subtitle %}{% if mode == 'Tambah' %}Tambahkan pelanggan baru{% else %}Update data pelanggan{% endif %}{% endblock %}

{% block content %}
<div class="card-custom" style="max-width: 720px;">
    <div class="card-header-custom">
        <h5><i class="bi bi-person-fill"></i> Data Pelanggan</h5>
    </div>
    <form method="POST">
        <div class="row g-3">
            <div class="col-md-12">
                <label class="form-label-custom">Nama Lengkap <span class="required">*</span></label>
                <input type="text" name="nama" class="form-control-custom" value="{{ pelanggan.nama if pelanggan else '' }}" required placeholder="contoh: Budi Santoso">
            </div>
            <div class="col-md-6">
                <label class="form-label-custom">Email</label>
                <input type="email" name="email" class="form-control-custom" value="{{ pelanggan.email if pelanggan else '' }}" placeholder="email@example.com">
            </div>
            <div class="col-md-6">
                <label class="form-label-custom">Nomor Telepon</label>
                <input type="text" name="telepon" class="form-control-custom" value="{{ pelanggan.telepon if pelanggan else '' }}" placeholder="08xxxxxxxxx">
            </div>
            <div class="col-md-12">
                <label class="form-label-custom">Alamat Lengkap</label>
                <textarea name="alamat" rows="3" class="form-control-custom" placeholder="Jl. Contoh No. 123, Kota">{{ pelanggan.alamat if pelanggan else '' }}</textarea>
            </div>
        </div>
        <div style="margin-top: 24px; display: flex; gap: 8px;">
            <button type="submit" class="btn-accent"><i class="bi bi-check-lg"></i> Simpan</button>
            <a href="{{ url_for('admin_pelanggan_list') }}" class="btn-ghost"><i class="bi bi-x-lg"></i> Batal</a>
        </div>
    </form>
</div>
{% endblock %}
""",

    "admin_pelanggan_list.html": r"""{% extends "admin_base.html" %}
{% block title %}Pelanggan{% endblock %}
{% block page_title %}Manajemen Pelanggan{% endblock %}
{% block page_subtitle %}Daftar pelanggan yang terdaftar di toko Anda{% endblock %}

{% block content %}
<div class="card-custom">
    <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; margin-bottom: 20px;">
        <form method="GET" style="display: flex; gap: 8px;">
            <div style="position: relative;">
                <i class="bi bi-search" style="position: absolute; left: 12px; top: 50%; transform: translateY(-50%); color: var(--muted); font-size: 13px;"></i>
                <input type="text" name="search" value="{{ search }}" placeholder="Cari nama atau email..." class="form-control-custom" style="width: 280px; padding-left: 36px;">
            </div>
            <button type="submit" class="btn-primary-custom"><i class="bi bi-search"></i> Cari</button>
            {% if search %}<a href="{{ url_for('admin_pelanggan_list') }}" class="btn-ghost"><i class="bi bi-x-circle"></i></a>{% endif %}
        </form>
        <a href="{{ url_for('admin_pelanggan_tambah') }}" class="btn-accent"><i class="bi bi-person-plus-fill"></i> Tambah Pelanggan</a>
    </div>

    {% if pelanggan_list %}
    <div style="overflow-x: auto;">
        <table class="table-custom">
            <thead>
                <tr>
                    <th style="width: 60px;">ID</th>
                    <th>Pelanggan</th>
                    <th>Kontak</th>
                    <th>Alamat</th>
                    <th style="width: 140px; text-align: right;">Aksi</th>
                </tr>
            </thead>
            <tbody>
                {% for p in pelanggan_list %}
                <tr>
                    <td><span style="color: var(--muted); font-weight: 600;">#{{ p.id }}</span></td>
                    <td>
                        <div style="display: flex; align-items: center; gap: 10px;">
                            <div style="width: 36px; height: 36px; border-radius: 50%; background: linear-gradient(135deg, var(--primary), var(--primary-dd)); color: white; display: flex; align-items: center; justify-content: center; font-weight: 700; font-size: 13px;">
                                {{ p.nama[0]|upper }}
                            </div>
                            <strong>{{ p.nama }}</strong>
                        </div>
                    </td>
                    <td>
                        {% if p.email %}<div style="font-size: 12px;"><i class="bi bi-envelope" style="color: var(--muted);"></i> {{ p.email }}</div>{% endif %}
                        {% if p.telepon %}<div style="font-size: 12px;"><i class="bi bi-telephone" style="color: var(--muted);"></i> {{ p.telepon }}</div>{% endif %}
                        {% if not p.email and not p.telepon %}<span style="color: var(--muted);">-</span>{% endif %}
                    </td>
                    <td style="color: var(--muted); font-size: 12px;">{{ (p.alamat[:50] + '...') if p.alamat and p.alamat|length > 50 else (p.alamat or '-') }}</td>
                    <td style="text-align: right;">
                        <a href="{{ url_for('admin_pelanggan_edit', pelanggan_id=p.id) }}" class="btn-primary-custom btn-sm-custom btn-icon" title="Edit"><i class="bi bi-pencil"></i></a>
                        <form method="POST" action="{{ url_for('admin_pelanggan_hapus', pelanggan_id=p.id) }}" style="display: inline;" onsubmit="return confirm('Yakin hapus pelanggan &quot;{{ p.nama }}&quot;? Semua pesanan terkait juga akan dihapus.');">
                            <button type="submit" class="btn-ghost btn-sm-custom btn-icon" style="background: #fee2e2; color: #991b1b;" title="Hapus"><i class="bi bi-trash"></i></button>
                        </form>
                    </td>
                </tr>
                {% endfor %}
            </tbody>
        </table>
    </div>
    {% else %}
    <div style="text-align: center; padding: 60px 24px;">
        <div style="width: 80px; height: 80px; background: var(--border-l); border-radius: 50%; display: inline-flex; align-items: center; justify-content: center; color: var(--muted); font-size: 36px; margin-bottom: 16px;">
            <i class="bi bi-people"></i>
        </div>
        <h5 style="font-weight: 700;">Belum ada pelanggan</h5>
        <p style="color: var(--muted); margin-bottom: 20px;">Tambahkan pelanggan baru atau tunggu order pertama dari toko.</p>
        <a href="{{ url_for('admin_pelanggan_tambah') }}" class="btn-accent"><i class="bi bi-person-plus-fill"></i> Tambah Pelanggan</a>
    </div>
    {% endif %}
</div>
{% endblock %}
""",

    "admin_pesanan_detail.html": r"""{% extends "admin_base.html" %}
{% block title %}Detail Pesanan #{{ pesanan.id }}{% endblock %}
{% block page_title %}Detail Pesanan #{{ pesanan.id }}{% endblock %}
{% block page_subtitle %}Lihat informasi lengkap dan kelola status pesanan{% endblock %}

{% block content %}
<!-- Status timeline -->
<div class="card-custom" style="margin-bottom: 16px;">
    {% set status_order = ['pending', 'diproses', 'dikirim', 'selesai'] %}
    {% set current_idx = status_order.index(pesanan.status) if pesanan.status in status_order else -1 %}
    {% if pesanan.status != 'dibatalkan' %}
    <div style="display: flex; justify-content: space-between; align-items: center; position: relative; padding: 0 20px;">
        <div style="position: absolute; top: 22px; left: 40px; right: 40px; height: 3px; background: var(--border-l); z-index: 1;"></div>
        <div style="position: absolute; top: 22px; left: 40px; height: 3px; background: var(--primary); z-index: 2; transition: width 0.5s; width: calc({{ (current_idx / 3 * 100)|round }}% - 80px); min-width: 0;"></div>

        {% for s in status_order %}
        {% set idx = loop.index0 %}
        <div style="text-align: center; position: relative; z-index: 3;">
            <div style="width: 44px; height: 44px; border-radius: 50%; margin: 0 auto; display: flex; align-items: center; justify-content: center;
                        background: {% if idx <= current_idx %}var(--primary){% else %}white{% endif %};
                        color: {% if idx <= current_idx %}white{% else %}var(--muted){% endif %};
                        border: 3px solid {% if idx <= current_idx %}var(--primary){% else %}var(--border){% endif %};
                        box-shadow: {% if idx == current_idx %}0 0 0 6px var(--primary-l){% else %}none{% endif %};">
                {% if idx < current_idx %}<i class="bi bi-check-lg" style="font-size: 18px;"></i>
                {% elif idx == current_idx %}<i class="bi bi-circle-fill" style="font-size: 12px;"></i>
                {% else %}<strong>{{ idx + 1 }}</strong>{% endif %}
            </div>
            <p style="margin: 8px 0 0; font-size: 11px; font-weight: 700; color: {% if idx <= current_idx %}var(--primary-dd){% else %}var(--muted){% endif %}; text-transform: uppercase; letter-spacing: 0.6px;">{{ s }}</p>
        </div>
        {% endfor %}
    </div>
    {% else %}
    <div style="background: #fee2e2; padding: 20px; border-radius: var(--radius); text-align: center; color: #991b1b;">
        <i class="bi bi-x-octagon-fill" style="font-size: 36px;"></i>
        <p style="margin: 8px 0 0; font-weight: 700; font-size: 16px;">Pesanan Dibatalkan</p>
        <p style="margin: 4px 0 0; font-size: 12px;">Stok produk telah dikembalikan</p>
    </div>
    {% endif %}
</div>

<div class="row g-3">
    <div class="col-md-8">
        <!-- Order items -->
        <div class="card-custom">
            <div class="card-header-custom">
                <h5><i class="bi bi-bag-fill"></i> Item Pesanan</h5>
            </div>
            <table class="table-custom">
                <thead>
                    <tr><th>Produk</th><th>Harga</th><th>Qty</th><th style="text-align: right;">Subtotal</th></tr>
                </thead>
                <tbody>
                    {% for d in detail %}
                    <tr>
                        <td><strong>{{ d.produk_nama }}</strong></td>
                        <td style="color: var(--muted);">{{ d.harga_satuan|rupiah }}</td>
                        <td><span style="background: var(--border-l); padding: 4px 10px; border-radius: 12px; font-weight: 700; font-size: 12px;">×{{ d.qty }}</span></td>
                        <td style="text-align: right;"><strong>{{ d.subtotal|rupiah }}</strong></td>
                    </tr>
                    {% endfor %}
                </tbody>
            </table>
            <div style="display: flex; justify-content: flex-end; margin-top: 16px; padding-top: 16px; border-top: 2px solid var(--text); align-items: center; gap: 16px;">
                <span style="color: var(--muted); font-size: 13px; font-weight: 600;">TOTAL PEMBAYARAN</span>
                <strong style="font-size: 24px; color: var(--accent-d); letter-spacing: -0.5px;">{{ pesanan.total|rupiah }}</strong>
            </div>

            {% if pesanan.catatan %}
            <div style="margin-top: 20px; padding: 14px; background: #fef3c7; border-radius: var(--radius); border-left: 3px solid #f59e0b;">
                <strong style="font-size: 12px; color: #92400e;"><i class="bi bi-sticky"></i> Catatan:</strong>
                <p style="margin: 4px 0 0; font-size: 13px;">{{ pesanan.catatan }}</p>
            </div>
            {% endif %}
        </div>
    </div>

    <div class="col-md-4">
        <!-- Order info -->
        <div class="card-custom" style="margin-bottom: 16px;">
            <div class="card-header-custom">
                <h5><i class="bi bi-info-circle-fill"></i> Info Pesanan</h5>
            </div>
            <div style="font-size: 13px;">
                <div style="display: flex; justify-content: space-between; padding: 8px 0; border-bottom: 1px solid var(--border-l);">
                    <span style="color: var(--muted);">ID Pesanan</span>
                    <strong>#{{ pesanan.id }}</strong>
                </div>
                <div style="display: flex; justify-content: space-between; padding: 8px 0; border-bottom: 1px solid var(--border-l);">
                    <span style="color: var(--muted);">Tanggal</span>
                    <strong>{{ pesanan.tanggal|tgl_id }}</strong>
                </div>
                <div style="display: flex; justify-content: space-between; padding: 8px 0;">
                    <span style="color: var(--muted);">Status</span>
                    <span class="badge-status badge-{{ pesanan.status }}">{{ pesanan.status }}</span>
                </div>
            </div>
        </div>

        <!-- Customer info -->
        <div class="card-custom" style="margin-bottom: 16px;">
            <div class="card-header-custom">
                <h5><i class="bi bi-person-fill"></i> Pelanggan</h5>
            </div>
            <div style="display: flex; align-items: center; gap: 12px; margin-bottom: 14px;">
                <div style="width: 44px; height: 44px; border-radius: 50%; background: linear-gradient(135deg, var(--primary), var(--primary-dd)); color: white; display: flex; align-items: center; justify-content: center; font-weight: 800; font-size: 18px;">{{ pesanan.pelanggan_nama[0]|upper }}</div>
                <div>
                    <strong>{{ pesanan.pelanggan_nama }}</strong>
                </div>
            </div>
            <div style="font-size: 12px; color: var(--text-2);">
                {% if pesanan.pelanggan_email %}<p style="margin: 6px 0;"><i class="bi bi-envelope" style="color: var(--muted); width: 16px;"></i> {{ pesanan.pelanggan_email }}</p>{% endif %}
                {% if pesanan.pelanggan_telepon %}<p style="margin: 6px 0;"><i class="bi bi-telephone" style="color: var(--muted); width: 16px;"></i> {{ pesanan.pelanggan_telepon }}</p>{% endif %}
                {% if pesanan.pelanggan_alamat %}<p style="margin: 6px 0;"><i class="bi bi-geo-alt" style="color: var(--muted); width: 16px;"></i> {{ pesanan.pelanggan_alamat }}</p>{% endif %}
            </div>
        </div>

        <!-- Update status -->
        <div class="card-custom">
            <div class="card-header-custom">
                <h5><i class="bi bi-arrow-repeat"></i> Update Status</h5>
            </div>
            <form method="POST" action="{{ url_for('admin_pesanan_update_status', pesanan_id=pesanan.id) }}">
                <label class="form-label-custom">Pilih Status Baru</label>
                <select name="status" class="form-control-custom" style="margin-bottom: 12px;">
                    {% for s in ['pending', 'diproses', 'dikirim', 'selesai', 'dibatalkan'] %}
                    <option value="{{ s }}" {% if pesanan.status == s %}selected{% endif %}>{{ s|capitalize }}</option>
                    {% endfor %}
                </select>
                <button type="submit" class="btn-accent" style="width: 100%; justify-content: center;" onclick="return confirm('Yakin update status pesanan?');">
                    <i class="bi bi-check-circle-fill"></i> Update Status
                </button>
            </form>
            <div style="margin-top: 12px; padding: 10px; background: #fef3c7; border-radius: var(--radius); border-left: 3px solid #f59e0b;">
                <p style="margin: 0; font-size: 11px; color: #92400e;">
                    💡 Status "dibatalkan" akan otomatis mengembalikan stok produk.
                </p>
            </div>
        </div>

        <a href="{{ url_for('admin_pesanan_list') }}" class="btn-ghost" style="width: 100%; justify-content: center; margin-top: 16px;">
            <i class="bi bi-arrow-left"></i> Kembali ke Daftar
        </a>
    </div>
</div>
{% endblock %}
""",

    "admin_pesanan_form.html": r"""{% extends "admin_base.html" %}
{% block title %}Buat Pesanan{% endblock %}
{% block page_title %}Buat Pesanan Manual{% endblock %}
{% block page_subtitle %}Tambahkan pesanan baru atas nama pelanggan{% endblock %}

{% block content %}
<form method="POST">
    <div class="row g-3">
        <div class="col-lg-8">
            <div class="card-custom">
                <div class="card-header-custom">
                    <h5><i class="bi bi-person-fill"></i> Informasi Pesanan</h5>
                </div>
                <div class="row g-3">
                    <div class="col-md-8">
                        <label class="form-label-custom">Pilih Pelanggan <span class="required">*</span></label>
                        <select name="pelanggan_id" class="form-control-custom" required>
                            <option value="">-- Pilih Pelanggan --</option>
                            {% for pl in pelanggan_list %}
                            <option value="{{ pl.id }}">{{ pl.nama }} {% if pl.telepon %}({{ pl.telepon }}){% endif %}</option>
                            {% endfor %}
                        </select>
                        {% if not pelanggan_list %}
                        <small style="color: var(--danger);">Belum ada pelanggan. <a href="{{ url_for('admin_pelanggan_tambah') }}">Tambah dulu</a>.</small>
                        {% endif %}
                    </div>
                    <div class="col-md-4">
                        <label class="form-label-custom">Catatan</label>
                        <input type="text" name="catatan" class="form-control-custom" placeholder="Opsional">
                    </div>
                </div>
            </div>

            <div class="card-custom" style="margin-top: 16px;">
                <div class="card-header-custom">
                    <h5><i class="bi bi-cart-fill"></i> Item Pesanan</h5>
                    <button type="button" id="add-item" class="btn-ghost btn-sm-custom"><i class="bi bi-plus-lg"></i> Tambah Item</button>
                </div>
                <div id="items-container">
                    <div class="item-row" style="display: grid; grid-template-columns: 1fr 100px 40px; gap: 10px; margin-bottom: 12px; align-items: end;">
                        <div>
                            <label class="form-label-custom">Produk</label>
                            <select name="produk_id[]" class="form-control-custom produk-select" required>
                                <option value="">-- Pilih Produk --</option>
                                {% for pr in produk_list %}
                                <option value="{{ pr.id }}" data-harga="{{ pr.harga }}" data-stok="{{ pr.stok }}">
                                    {{ pr.nama }} — {{ pr.harga|rupiah }} (stok: {{ pr.stok }})
                                </option>
                                {% endfor %}
                            </select>
                        </div>
                        <div>
                            <label class="form-label-custom">Qty</label>
                            <input type="number" name="qty[]" min="1" value="1" class="form-control-custom qty-input" required>
                        </div>
                        <div>
                            <label class="form-label-custom">&nbsp;</label>
                            <button type="button" class="btn-ghost btn-sm-custom remove-item" style="background: #fee2e2; color: #991b1b; width: 100%; height: 38px; justify-content: center;"><i class="bi bi-trash"></i></button>
                        </div>
                    </div>
                </div>
            </div>
        </div>

        <div class="col-lg-4">
            <div class="card-custom" style="position: sticky; top: 20px;">
                <div class="card-header-custom">
                    <h5><i class="bi bi-receipt"></i> Ringkasan</h5>
                </div>
                <div style="background: linear-gradient(135deg, var(--primary-l), var(--primary-ll)); border-radius: var(--radius); padding: 20px; text-align: center; margin-bottom: 16px;">
                    <p style="margin: 0; color: var(--muted); font-size: 11px; text-transform: uppercase; letter-spacing: 1px; font-weight: 700;">Total Pesanan</p>
                    <p id="total-display" style="margin: 6px 0 0; font-size: 28px; font-weight: 800; color: var(--primary-dd); letter-spacing: -0.5px;">Rp 0</p>
                </div>
                <button type="submit" class="btn-accent" style="width: 100%; justify-content: center; padding: 12px;">
                    <i class="bi bi-check-circle-fill"></i> Buat Pesanan
                </button>
                <a href="{{ url_for('admin_pesanan_list') }}" class="btn-ghost" style="width: 100%; justify-content: center; margin-top: 8px;">
                    <i class="bi bi-x-lg"></i> Batal
                </a>
                <p style="font-size: 11px; color: var(--muted); margin: 12px 0 0; text-align: center;">
                    <i class="bi bi-info-circle"></i> Stok produk akan otomatis dikurangi
                </p>
            </div>
        </div>
    </div>
</form>
{% endblock %}

{% block scripts %}
<script>
const container = document.getElementById('items-container');
const totalDisplay = document.getElementById('total-display');

function rupiah(n) {
    return 'Rp ' + Math.floor(n).toLocaleString('id-ID');
}

function hitungTotal() {
    let total = 0;
    container.querySelectorAll('.item-row').forEach(row => {
        const sel = row.querySelector('.produk-select');
        const qty = parseInt(row.querySelector('.qty-input').value) || 0;
        const opt = sel.options[sel.selectedIndex];
        if (opt && opt.value) {
            const harga = parseFloat(opt.dataset.harga) || 0;
            total += harga * qty;
        }
    });
    totalDisplay.textContent = rupiah(total);
}

function bindRow(row) {
    row.querySelector('.produk-select').addEventListener('change', hitungTotal);
    row.querySelector('.qty-input').addEventListener('input', hitungTotal);
    row.querySelector('.remove-item').addEventListener('click', () => {
        if (container.querySelectorAll('.item-row').length > 1) {
            row.remove();
            hitungTotal();
        } else {
            alert('Pesanan harus memiliki minimal 1 item.');
        }
    });
}

document.querySelectorAll('.item-row').forEach(bindRow);

document.getElementById('add-item').addEventListener('click', () => {
    const first = container.querySelector('.item-row');
    const clone = first.cloneNode(true);
    clone.querySelector('.produk-select').value = '';
    clone.querySelector('.qty-input').value = 1;
    container.appendChild(clone);
    bindRow(clone);
});
</script>
{% endblock %}
""",

    "admin_pesanan_list.html": r"""{% extends "admin_base.html" %}
{% block title %}Pesanan{% endblock %}
{% block page_title %}Manajemen Pesanan{% endblock %}
{% block page_subtitle %}Pantau dan kelola semua pesanan yang masuk{% endblock %}

{% block content %}
<!-- Quick filter chips -->
<div style="display: flex; gap: 8px; margin-bottom: 16px; flex-wrap: wrap;">
    <a href="{{ url_for('admin_pesanan_list') }}" class="badge-status" style="text-decoration: none; padding: 8px 16px; font-size: 12px; {% if not status %}background: var(--primary); color: white;{% else %}background: var(--card); color: var(--text); border: 1px solid var(--border);{% endif %}">
        Semua
    </a>
    {% for s in ['pending', 'diproses', 'dikirim', 'selesai', 'dibatalkan'] %}
    <a href="{{ url_for('admin_pesanan_list', status=s) }}" class="badge-status" style="text-decoration: none; padding: 8px 16px; font-size: 12px; {% if status == s %}background: var(--primary); color: white;{% endif %}">
        {{ s|capitalize }}
    </a>
    {% endfor %}
</div>

<div class="card-custom">
    <div style="display: flex; justify-content: space-between; align-items: end; flex-wrap: wrap; gap: 12px; margin-bottom: 20px;">
        <form method="GET" class="filter-strip">
            <input type="hidden" name="status" value="{{ status }}">
            <div class="filter-item">
                <label>Cari Pelanggan</label>
                <input type="text" name="search" value="{{ search }}" class="form-control-custom" placeholder="Nama pelanggan..." style="width: 200px;">
            </div>
            <div class="filter-item">
                <label>Dari Tanggal</label>
                <input type="date" name="tgl_mulai" value="{{ tgl_mulai }}" class="form-control-custom" style="width: 160px;">
            </div>
            <div class="filter-item">
                <label>Sampai Tanggal</label>
                <input type="date" name="tgl_akhir" value="{{ tgl_akhir }}" class="form-control-custom" style="width: 160px;">
            </div>
            <div class="filter-item">
                <button type="submit" class="btn-primary-custom"><i class="bi bi-funnel-fill"></i> Terapkan</button>
                {% if status or tgl_mulai or tgl_akhir or search %}
                <a href="{{ url_for('admin_pesanan_list') }}" class="btn-ghost"><i class="bi bi-x-circle"></i></a>
                {% endif %}
            </div>
        </form>
        <a href="{{ url_for('admin_pesanan_tambah') }}" class="btn-accent"><i class="bi bi-plus-circle-fill"></i> Buat Pesanan Manual</a>
    </div>

    {% if pesanan_list %}
    <div style="overflow-x: auto;">
        <table class="table-custom">
            <thead>
                <tr>
                    <th style="width: 90px;">ID</th>
                    <th>Pelanggan</th>
                    <th>Tanggal</th>
                    <th>Total</th>
                    <th>Status</th>
                    <th style="width: 100px; text-align: right;">Aksi</th>
                </tr>
            </thead>
            <tbody>
                {% for p in pesanan_list %}
                <tr>
                    <td><strong style="color: var(--primary-dd);">#{{ p.id }}</strong></td>
                    <td>
                        <div style="display: flex; align-items: center; gap: 10px;">
                            <div style="width: 32px; height: 32px; border-radius: 50%; background: var(--primary-l); color: var(--primary-dd); display: flex; align-items: center; justify-content: center; font-weight: 700; font-size: 12px;">{{ p.pelanggan_nama[0]|upper }}</div>
                            <span>{{ p.pelanggan_nama }}</span>
                        </div>
                    </td>
                    <td style="color: var(--muted); font-size: 12px;">{{ p.tanggal|tgl_id }}</td>
                    <td><strong style="color: var(--accent-d);">{{ p.total|rupiah }}</strong></td>
                    <td><span class="badge-status badge-{{ p.status }}">{{ p.status }}</span></td>
                    <td style="text-align: right;">
                        <a href="{{ url_for('admin_pesanan_detail', pesanan_id=p.id) }}" class="btn-primary-custom btn-sm-custom"><i class="bi bi-eye"></i> Detail</a>
                    </td>
                </tr>
                {% endfor %}
            </tbody>
        </table>
    </div>
    <div style="margin-top: 16px; color: var(--muted); font-size: 13px;">
        Menampilkan <strong>{{ pesanan_list|length }}</strong> pesanan
    </div>
    {% else %}
    <div style="text-align: center; padding: 60px 24px;">
        <div style="width: 80px; height: 80px; background: var(--border-l); border-radius: 50%; display: inline-flex; align-items: center; justify-content: center; color: var(--muted); font-size: 36px; margin-bottom: 16px;">
            <i class="bi bi-inbox"></i>
        </div>
        <h5 style="font-weight: 700;">Belum ada pesanan</h5>
        <p style="color: var(--muted);">Pesanan dari customer akan muncul di sini.</p>
    </div>
    {% endif %}
</div>
{% endblock %}
""",

    "admin_produk_form.html": r"""{% extends "admin_base.html" %}
{% block title %}{{ mode }} Produk{% endblock %}
{% block page_title %}{{ mode }} Produk{% endblock %}
{% block page_subtitle %}{% if mode == 'Tambah' %}Tambahkan produk baru ke katalog toko{% else %}Update informasi produk{% endif %}{% endblock %}

{% block content %}
<form method="POST">
    <div class="row g-3">
        <div class="col-lg-8">
            <div class="card-custom">
                <div class="card-header-custom">
                    <h5><i class="bi bi-info-circle"></i> Informasi Produk</h5>
                </div>
                <div class="row g-3">
                    <div class="col-md-12">
                        <label class="form-label-custom">Nama Produk <span class="required">*</span></label>
                        <input type="text" name="nama" class="form-control-custom" value="{{ produk.nama if produk else '' }}" required placeholder="contoh: Indomie Goreng Spesial">
                    </div>
                    <div class="col-md-12">
                        <label class="form-label-custom">Deskripsi</label>
                        <textarea name="deskripsi" rows="4" class="form-control-custom" placeholder="Jelaskan keunggulan produk ini...">{{ produk.deskripsi if produk else '' }}</textarea>
                    </div>
                    <div class="col-md-12">
                        <label class="form-label-custom">URL Gambar Produk</label>
                        <input type="url" name="gambar_url" id="gambar-url-input" class="form-control-custom" value="{{ produk.gambar_url if produk else '' }}" placeholder="https://example.com/gambar.jpg">
                        <small style="color: var(--muted); font-size: 11px;">Paste URL gambar dari Unsplash, Imgur, atau hosting lain. Preview akan muncul otomatis.</small>
                    </div>
                </div>
            </div>

            <div class="card-custom" style="margin-top: 16px;">
                <div class="card-header-custom">
                    <h5><i class="bi bi-tag-fill"></i> Harga & Stok</h5>
                </div>
                <div class="row g-3">
                    <div class="col-md-4">
                        <label class="form-label-custom">Harga (Rp) <span class="required">*</span></label>
                        <input type="number" name="harga" min="0" step="100" class="form-control-custom" value="{{ produk.harga if produk else '' }}" required placeholder="0">
                    </div>
                    <div class="col-md-4">
                        <label class="form-label-custom">Stok <span class="required">*</span></label>
                        <input type="number" name="stok" min="0" class="form-control-custom" value="{{ produk.stok if produk else '0' }}" required>
                    </div>
                    <div class="col-md-4">
                        <label class="form-label-custom">Kategori</label>
                        <select name="kategori_id" class="form-control-custom">
                            <option value="">-- Pilih Kategori --</option>
                            {% for k in kategori %}
                            <option value="{{ k.id }}" {% if produk and produk.kategori_id == k.id %}selected{% endif %}>{{ k.nama }}</option>
                            {% endfor %}
                        </select>
                    </div>
                </div>
            </div>

            <div style="margin-top: 16px; display: flex; gap: 10px;">
                <button type="submit" class="btn-accent"><i class="bi bi-check-lg"></i> Simpan Produk</button>
                <a href="{{ url_for('admin_produk_list') }}" class="btn-ghost"><i class="bi bi-x-lg"></i> Batal</a>
            </div>
        </div>

        <!-- Live Preview -->
        <div class="col-lg-4">
            <div class="card-custom" style="position: sticky; top: 20px;">
                <div class="card-header-custom">
                    <h5><i class="bi bi-eye"></i> Preview di Toko</h5>
                </div>
                <div id="preview-container" style="background: white; border-radius: 8px; overflow: hidden; border: 1px solid var(--border);">
                    <div id="preview-image" style="aspect-ratio: 1; background: var(--border-l); position: relative;">
                        {% if produk and produk.gambar_url %}
                            <img src="{{ produk.gambar_url }}" style="width: 100%; height: 100%; object-fit: cover;">
                        {% else %}
                            <div style="width:100%;height:100%;display:flex;align-items:center;justify-content:center;background:linear-gradient(135deg,#e8f5e9,#c8e6c9);color:var(--primary);font-size:48px;"><i class="bi bi-box-seam"></i></div>
                        {% endif %}
                    </div>
                    <div style="padding: 12px;">
                        <p style="font-size: 13px; font-weight: 500; line-height: 1.3; margin: 0 0 8px; min-height: 34px;" id="preview-nama">{{ produk.nama if produk else 'Nama produk muncul di sini' }}</p>
                        <p style="font-size: 18px; font-weight: 800; color: var(--text); margin: 0;" id="preview-harga">{% if produk %}{{ produk.harga|rupiah }}{% else %}Rp 0{% endif %}</p>
                        <p style="font-size: 11px; color: var(--muted); margin: 6px 0 0;"><i class="bi bi-box"></i> Stok: <span id="preview-stok">{% if produk %}{{ produk.stok }}{% else %}0{% endif %}</span></p>
                    </div>
                </div>
                <p style="font-size: 11px; color: var(--muted); margin: 12px 0 0; text-align: center;">
                    <i class="bi bi-info-circle"></i> Preview real-time saat Anda mengisi form
                </p>
            </div>
        </div>
    </div>
</form>
{% endblock %}

{% block scripts %}
<script>
const namaInput  = document.querySelector('input[name="nama"]');
const hargaInput = document.querySelector('input[name="harga"]');
const stokInput  = document.querySelector('input[name="stok"]');
const urlInput   = document.getElementById('gambar-url-input');
const previewImg = document.getElementById('preview-image');
const previewNama = document.getElementById('preview-nama');
const previewHarga = document.getElementById('preview-harga');
const previewStok = document.getElementById('preview-stok');

function rupiah(n) {
    return 'Rp ' + Math.floor(n || 0).toLocaleString('id-ID');
}

namaInput.addEventListener('input', () => {
    previewNama.textContent = namaInput.value || 'Nama produk muncul di sini';
});
hargaInput.addEventListener('input', () => {
    previewHarga.textContent = rupiah(parseFloat(hargaInput.value));
});
stokInput.addEventListener('input', () => {
    previewStok.textContent = stokInput.value || '0';
});
urlInput.addEventListener('input', () => {
    const url = urlInput.value.trim();
    if (url) {
        previewImg.innerHTML = `<img src="${url}" style="width: 100%; height: 100%; object-fit: cover;" onerror="this.parentNode.innerHTML='<div style=&quot;width:100%;height:100%;display:flex;align-items:center;justify-content:center;background:linear-gradient(135deg,#fee2e2,#fecaca);color:#991b1b;font-size:48px;&quot;><i class=&quot;bi bi-image-alt&quot;></i></div>'">`;
    } else {
        previewImg.innerHTML = `<div style="width:100%;height:100%;display:flex;align-items:center;justify-content:center;background:linear-gradient(135deg,#e8f5e9,#c8e6c9);color:var(--primary);font-size:48px;"><i class="bi bi-box-seam"></i></div>`;
    }
});
</script>
{% endblock %}
""",

    "admin_produk_list.html": r"""{% extends "admin_base.html" %}
{% block title %}Produk{% endblock %}
{% block page_title %}Manajemen Produk{% endblock %}
{% block page_subtitle %}Kelola katalog produk yang tersedia di toko{% endblock %}

{% block content %}
<div class="card-custom">
    <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; margin-bottom: 20px;">
        <form method="GET" class="filter-strip">
            <div class="filter-item">
                <label>Cari Produk</label>
                <div style="position: relative;">
                    <i class="bi bi-search" style="position: absolute; left: 12px; top: 50%; transform: translateY(-50%); color: var(--muted); font-size: 13px;"></i>
                    <input type="text" name="search" value="{{ search }}" placeholder="Nama produk..." class="form-control-custom" style="width: 220px; padding-left: 36px;">
                </div>
            </div>
            <div class="filter-item">
                <label>Kategori</label>
                <select name="kategori" class="form-control-custom" style="width: 180px;">
                    <option value="">Semua Kategori</option>
                    {% for k in kategori %}
                    <option value="{{ k.id }}" {% if selected_kategori == k.id %}selected{% endif %}>{{ k.nama }}</option>
                    {% endfor %}
                </select>
            </div>
            <div class="filter-item">
                <button type="submit" class="btn-primary-custom"><i class="bi bi-funnel-fill"></i> Filter</button>
                {% if search or selected_kategori %}
                <a href="{{ url_for('admin_produk_list') }}" class="btn-ghost"><i class="bi bi-x-circle"></i> Reset</a>
                {% endif %}
            </div>
        </form>
        <a href="{{ url_for('admin_produk_tambah') }}" class="btn-accent"><i class="bi bi-plus-circle-fill"></i> Tambah Produk Baru</a>
    </div>

    {% if produk_list %}
    <div style="overflow-x: auto;">
        <table class="table-custom">
            <thead>
                <tr>
                    <th style="width: 60px;">ID</th>
                    <th style="width: 80px;">Foto</th>
                    <th>Nama Produk</th>
                    <th>Kategori</th>
                    <th>Harga</th>
                    <th>Stok</th>
                    <th style="width: 140px; text-align: right;">Aksi</th>
                </tr>
            </thead>
            <tbody>
                {% for p in produk_list %}
                <tr>
                    <td><span style="color: var(--muted); font-weight: 600;">#{{ p.id }}</span></td>
                    <td>
                        <div style="width: 56px; height: 56px; background: var(--border-l); border-radius: var(--radius); overflow: hidden;">
                            {% if p.gambar_url %}
                                <img src="{{ p.gambar_url }}" alt="" style="width: 100%; height: 100%; object-fit: cover;" onerror="this.style.display='none'; this.parentNode.innerHTML += '<div style=&quot;width:100%;height:100%;display:flex;align-items:center;justify-content:center;color:var(--muted);&quot;><i class=&quot;bi bi-image&quot;></i></div>';">
                            {% else %}
                                <div style="width:100%;height:100%;display:flex;align-items:center;justify-content:center;color:var(--muted);"><i class="bi bi-image"></i></div>
                            {% endif %}
                        </div>
                    </td>
                    <td>
                        <strong>{{ p.nama }}</strong>
                        {% if p.deskripsi %}<br><small style="color: var(--muted);">{{ p.deskripsi[:60] }}{% if p.deskripsi|length > 60 %}...{% endif %}</small>{% endif %}
                    </td>
                    <td>
                        {% if p.kategori_nama %}
                            <span style="background: var(--primary-l); color: var(--primary-dd); padding: 4px 10px; border-radius: 12px; font-size: 11px; font-weight: 600;">{{ p.kategori_nama }}</span>
                        {% else %}
                            <span style="color: var(--muted);">-</span>
                        {% endif %}
                    </td>
                    <td><strong style="color: var(--accent-d);">{{ p.harga|rupiah }}</strong></td>
                    <td>
                        {% if p.stok <= 0 %}
                            <span style="background: #fee2e2; color: #991b1b; padding: 4px 10px; border-radius: 12px; font-size: 11px; font-weight: 700;"><i class="bi bi-x-circle-fill"></i> Habis</span>
                        {% elif p.stok <= 10 %}
                            <span style="color: var(--warning); font-weight: 700;"><i class="bi bi-exclamation-triangle-fill"></i> {{ p.stok }}</span>
                        {% else %}
                            <span style="color: var(--success); font-weight: 600;">{{ p.stok }} unit</span>
                        {% endif %}
                    </td>
                    <td style="text-align: right;">
                        <a href="{{ url_for('shop_produk_detail', produk_id=p.id) }}" target="_blank" class="btn-ghost btn-sm-custom btn-icon" title="Lihat di toko"><i class="bi bi-eye"></i></a>
                        <a href="{{ url_for('admin_produk_edit', produk_id=p.id) }}" class="btn-primary-custom btn-sm-custom btn-icon" title="Edit"><i class="bi bi-pencil"></i></a>
                        <form method="POST" action="{{ url_for('admin_produk_hapus', produk_id=p.id) }}" style="display: inline;" onsubmit="return confirm('Yakin hapus produk &quot;{{ p.nama }}&quot;?');">
                            <button type="submit" class="btn-ghost btn-sm-custom btn-icon" style="background: #fee2e2; color: #991b1b;" title="Hapus"><i class="bi bi-trash"></i></button>
                        </form>
                    </td>
                </tr>
                {% endfor %}
            </tbody>
        </table>
    </div>
    <div style="margin-top: 16px; color: var(--muted); font-size: 13px; display: flex; justify-content: space-between; align-items: center;">
        <span>Menampilkan <strong>{{ produk_list|length }}</strong> produk</span>
    </div>
    {% else %}
    <div style="text-align: center; padding: 60px 24px;">
        <div style="width: 80px; height: 80px; background: var(--border-l); border-radius: 50%; display: inline-flex; align-items: center; justify-content: center; color: var(--muted); font-size: 36px; margin-bottom: 16px;">
            <i class="bi bi-inbox"></i>
        </div>
        <h5 style="font-weight: 700;">Tidak ada produk yang cocok</h5>
        <p style="color: var(--muted); margin-bottom: 20px;">Coba ubah filter atau tambahkan produk baru.</p>
        <a href="{{ url_for('admin_produk_tambah') }}" class="btn-accent"><i class="bi bi-plus-circle-fill"></i> Tambah Produk Baru</a>
    </div>
    {% endif %}
</div>
{% endblock %}
""",

    "public_base.html": r"""<!DOCTYPE html>
<html lang="id">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{% block title %}TokoKu{% endblock %} - Belanja Online Praktis</title>
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.2/dist/css/bootstrap.min.css" rel="stylesheet">
    <link href="https://cdn.jsdelivr.net/npm/bootstrap-icons@1.11.1/font/bootstrap-icons.css" rel="stylesheet">
    <style>
        :root {
            --primary:   #00aa5b;
            --primary-d: #008c4a;
            --primary-l: #e6f7ef;
            --accent:    #ff5722;
            --accent-d:  #e64a19;
            --accent-l:  #fff3e0;
            --bg:        #f5f5f5;
            --card:      #ffffff;
            --text:      #212121;
            --muted:     #757575;
            --border:    #e0e0e0;
            --success:   #4caf50;
            --warning:   #ff9800;
            --danger:    #f44336;
        }
        * { box-sizing: border-box; }
        body {
            font-family: -apple-system, "Segoe UI", Roboto, "Helvetica Neue", sans-serif;
            background: var(--bg);
            color: var(--text);
            margin: 0;
            line-height: 1.5;
        }
        a { text-decoration: none; color: inherit; }

        /* === Top notif bar === */
        .topbar-promo {
            background: linear-gradient(90deg, var(--accent) 0%, var(--accent-d) 100%);
            color: white;
            padding: 6px 0;
            font-size: 12px;
            text-align: center;
            font-weight: 500;
        }

        /* === Header === */
        .header {
            background: var(--primary);
            padding: 14px 0;
            position: sticky;
            top: 0;
            z-index: 1000;
            box-shadow: 0 2px 8px rgba(0,0,0,0.1);
        }
        .header-inner {
            max-width: 1280px;
            margin: 0 auto;
            padding: 0 16px;
            display: flex;
            align-items: center;
            gap: 20px;
        }
        .brand {
            color: white;
            font-size: 24px;
            font-weight: 800;
            letter-spacing: -0.5px;
            display: flex;
            align-items: center;
            gap: 8px;
        }
        .brand-icon {
            width: 36px; height: 36px;
            background: white; color: var(--primary);
            border-radius: 10px;
            display: flex; align-items: center; justify-content: center;
            font-size: 20px;
        }
        .search-bar {
            flex: 1;
            position: relative;
            max-width: 700px;
        }
        .search-bar input {
            width: 100%;
            padding: 10px 44px 10px 16px;
            border: none;
            border-radius: 8px;
            font-size: 14px;
            outline: none;
        }
        .search-bar button {
            position: absolute;
            right: 4px; top: 4px;
            background: var(--accent);
            color: white;
            border: none;
            width: 36px; height: 36px;
            border-radius: 6px;
            cursor: pointer;
        }
        .header-actions {
            display: flex;
            gap: 16px;
            align-items: center;
        }
        .header-actions a {
            color: white;
            position: relative;
            display: flex; align-items: center; gap: 6px;
            font-size: 13px;
            font-weight: 500;
            padding: 8px 12px;
            border-radius: 8px;
            transition: background 0.2s;
        }
        .header-actions a:hover { background: rgba(255,255,255,0.15); }
        .header-actions i { font-size: 20px; }
        .cart-badge {
            position: absolute;
            top: 2px; right: -2px;
            background: var(--accent);
            color: white;
            font-size: 10px;
            font-weight: 700;
            min-width: 18px;
            height: 18px;
            border-radius: 9px;
            display: flex; align-items: center; justify-content: center;
            padding: 0 5px;
        }

        /* === Categories nav === */
        .cat-nav {
            background: white;
            border-bottom: 1px solid var(--border);
            overflow-x: auto;
        }
        .cat-nav-inner {
            max-width: 1280px;
            margin: 0 auto;
            padding: 12px 16px;
            display: flex;
            gap: 8px;
            white-space: nowrap;
        }
        .cat-chip {
            padding: 6px 16px;
            border-radius: 20px;
            font-size: 13px;
            font-weight: 500;
            color: var(--text);
            background: var(--bg);
            transition: all 0.2s;
            border: 1px solid transparent;
        }
        .cat-chip:hover { background: var(--primary-l); color: var(--primary); }
        .cat-chip.active { background: var(--primary); color: white; }

        /* === Container === */
        .container-main {
            max-width: 1280px;
            margin: 0 auto;
            padding: 24px 16px;
        }

        /* === Hero Banner === */
        .hero {
            background: linear-gradient(135deg, #00aa5b 0%, #007a3f 100%);
            border-radius: 16px;
            padding: 48px 40px;
            color: white;
            margin-bottom: 24px;
            position: relative;
            overflow: hidden;
        }
        .hero::before {
            content: '';
            position: absolute;
            right: -50px; top: -50px;
            width: 300px; height: 300px;
            background: rgba(255,255,255,0.08);
            border-radius: 50%;
        }
        .hero::after {
            content: '';
            position: absolute;
            right: 100px; bottom: -100px;
            width: 200px; height: 200px;
            background: rgba(255,255,255,0.05);
            border-radius: 50%;
        }
        .hero h1 {
            font-size: 36px;
            font-weight: 800;
            margin: 0 0 12px;
            position: relative;
        }
        .hero p {
            font-size: 16px;
            margin: 0 0 24px;
            opacity: 0.95;
            max-width: 500px;
        }
        .hero .badge-promo {
            display: inline-block;
            background: var(--accent);
            color: white;
            padding: 4px 12px;
            border-radius: 20px;
            font-size: 12px;
            font-weight: 700;
            margin-bottom: 16px;
            text-transform: uppercase;
            letter-spacing: 0.5px;
        }
        .hero .btn-cta {
            background: white;
            color: var(--primary);
            padding: 12px 28px;
            border-radius: 8px;
            font-weight: 700;
            display: inline-flex;
            align-items: center;
            gap: 8px;
            transition: transform 0.2s;
        }
        .hero .btn-cta:hover { transform: translateY(-2px); }

        /* === Feature strip === */
        .features-strip {
            background: white;
            border-radius: 12px;
            padding: 20px;
            margin-bottom: 24px;
            display: grid;
            grid-template-columns: repeat(4, 1fr);
            gap: 16px;
        }
        .feature-item {
            display: flex; align-items: center; gap: 12px;
        }
        .feature-icon {
            width: 44px; height: 44px;
            background: var(--primary-l);
            color: var(--primary);
            border-radius: 10px;
            display: flex; align-items: center; justify-content: center;
            font-size: 20px;
            flex-shrink: 0;
        }
        .feature-item h6 { margin: 0; font-size: 13px; font-weight: 700; }
        .feature-item p { margin: 0; font-size: 11px; color: var(--muted); }

        /* === Section header === */
        .section-header {
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 16px;
        }
        .section-header h2 {
            margin: 0;
            font-size: 22px;
            font-weight: 800;
            letter-spacing: -0.3px;
        }
        .section-header h2 i { color: var(--accent); }

        /* === Product Grid === */
        .product-grid {
            display: grid;
            grid-template-columns: repeat(auto-fill, minmax(200px, 1fr));
            gap: 12px;
        }
        .product-card {
            background: white;
            border-radius: 8px;
            overflow: hidden;
            transition: all 0.2s;
            border: 1px solid var(--border);
            display: flex; flex-direction: column;
        }
        .product-card:hover {
            transform: translateY(-2px);
            box-shadow: 0 4px 12px rgba(0,0,0,0.1);
            border-color: var(--primary);
        }
        .product-image {
            width: 100%;
            aspect-ratio: 1;
            background: var(--bg);
            position: relative;
            overflow: hidden;
        }
        .product-image img {
            width: 100%; height: 100%;
            object-fit: cover;
        }
        .product-image-placeholder {
            width: 100%; height: 100%;
            display: flex; align-items: center; justify-content: center;
            background: linear-gradient(135deg, #e8f5e9 0%, #c8e6c9 100%);
            color: var(--primary);
            font-size: 48px;
        }
        .product-badge {
            position: absolute;
            top: 8px; left: 8px;
            background: var(--accent);
            color: white;
            font-size: 10px;
            font-weight: 700;
            padding: 3px 8px;
            border-radius: 4px;
            text-transform: uppercase;
        }
        .product-badge.sold-out { background: #757575; }
        .product-info {
            padding: 12px;
            flex: 1;
            display: flex; flex-direction: column;
        }
        .product-name {
            font-size: 13px;
            font-weight: 500;
            line-height: 1.3;
            margin: 0 0 8px;
            display: -webkit-box;
            -webkit-line-clamp: 2;
            -webkit-box-orient: vertical;
            overflow: hidden;
            min-height: 34px;
        }
        .product-price {
            font-size: 18px;
            font-weight: 800;
            color: var(--text);
            margin: 0 0 4px;
        }
        .product-meta {
            display: flex;
            gap: 4px;
            margin-top: auto;
            padding-top: 8px;
            font-size: 11px;
            color: var(--muted);
            align-items: center;
            flex-wrap: wrap;
        }
        .product-meta .cat-tag {
            background: var(--primary-l);
            color: var(--primary);
            padding: 2px 6px;
            border-radius: 4px;
            font-weight: 600;
        }

        /* === Buttons === */
        .btn-add-cart {
            background: var(--primary);
            color: white;
            border: none;
            padding: 8px 14px;
            border-radius: 6px;
            font-size: 12px;
            font-weight: 700;
            cursor: pointer;
            display: inline-flex; align-items: center; gap: 6px;
            transition: background 0.2s;
        }
        .btn-add-cart:hover { background: var(--primary-d); color: white; }
        .btn-add-cart:disabled { background: var(--muted); cursor: not-allowed; }

        .btn-primary-shop {
            background: var(--primary); color: white; border: none;
            padding: 12px 24px; border-radius: 8px; font-weight: 700;
            cursor: pointer; display: inline-flex; align-items: center; gap: 8px;
        }
        .btn-primary-shop:hover { background: var(--primary-d); color: white; }
        .btn-accent-shop {
            background: var(--accent); color: white; border: none;
            padding: 12px 24px; border-radius: 8px; font-weight: 700;
            cursor: pointer; display: inline-flex; align-items: center; gap: 8px;
        }
        .btn-accent-shop:hover { background: var(--accent-d); color: white; }
        .btn-outline-shop {
            background: white; color: var(--primary); border: 1.5px solid var(--primary);
            padding: 10px 22px; border-radius: 8px; font-weight: 700;
            cursor: pointer; display: inline-flex; align-items: center; gap: 8px;
        }
        .btn-outline-shop:hover { background: var(--primary-l); color: var(--primary); }

        /* === Page card === */
        .page-card {
            background: white;
            border-radius: 12px;
            padding: 24px;
            margin-bottom: 16px;
        }

        /* === Form === */
        .form-input {
            width: 100%;
            padding: 10px 14px;
            border: 1px solid var(--border);
            border-radius: 8px;
            font-size: 14px;
            outline: none;
            transition: border 0.2s;
        }
        .form-input:focus { border-color: var(--primary); }
        .form-label-shop { font-weight: 600; font-size: 13px; margin-bottom: 6px; display: block; }

        /* === Flash === */
        .flash-shop { padding: 12px 16px; border-radius: 8px; margin-bottom: 16px; font-size: 14px; font-weight: 500; }
        .flash-shop.success { background: #e8f5e9; color: #2e7d32; border-left: 4px solid var(--success); }
        .flash-shop.danger  { background: #ffebee; color: #c62828; border-left: 4px solid var(--danger); }
        .flash-shop.warning { background: #fff3e0; color: #ef6c00; border-left: 4px solid var(--warning); }
        .flash-shop.info    { background: #e3f2fd; color: #1565c0; border-left: 4px solid #2196f3; }

        /* === Status badges === */
        .badge-status-shop {
            padding: 4px 12px; border-radius: 20px;
            font-size: 11px; font-weight: 700;
            text-transform: uppercase; letter-spacing: 0.5px;
            display: inline-block;
        }
        .bs-pending    { background: #fff3e0; color: #ef6c00; }
        .bs-diproses   { background: #e3f2fd; color: #1565c0; }
        .bs-dikirim    { background: #e8eaf6; color: #283593; }
        .bs-selesai    { background: #e8f5e9; color: #2e7d32; }
        .bs-dibatalkan { background: #ffebee; color: #c62828; }

        /* === Footer === */
        .footer {
            background: #1a1a1a;
            color: white;
            padding: 40px 0 20px;
            margin-top: 60px;
        }
        .footer-inner {
            max-width: 1280px;
            margin: 0 auto;
            padding: 0 16px;
            display: grid;
            grid-template-columns: 2fr 1fr 1fr 1fr;
            gap: 32px;
        }
        .footer h6 { color: white; font-weight: 700; margin-bottom: 16px; }
        .footer p, .footer a { color: #aaa; font-size: 13px; }
        .footer a:hover { color: white; }
        .footer ul { list-style: none; padding: 0; margin: 0; }
        .footer ul li { margin-bottom: 8px; }
        .footer-bottom {
            max-width: 1280px;
            margin: 32px auto 0;
            padding: 20px 16px 0;
            border-top: 1px solid #333;
            color: #aaa;
            font-size: 12px;
            text-align: center;
        }

        /* === Mobile === */
        @media (max-width: 768px) {
            .features-strip { grid-template-columns: repeat(2, 1fr); }
            .footer-inner { grid-template-columns: 1fr 1fr; }
            .header-inner { flex-wrap: wrap; }
            .search-bar { order: 3; flex-basis: 100%; }
            .hero { padding: 32px 24px; }
            .hero h1 { font-size: 24px; }
            .product-grid { grid-template-columns: repeat(2, 1fr); }
        }
    </style>
</head>
<body>

<div class="topbar-promo">
    🎉 Gratis ongkir untuk pembelian di atas Rp 100.000! Belanja sekarang juga.
</div>

<header class="header">
    <div class="header-inner">
        <a href="{{ url_for('shop_index') }}" class="brand">
            <span class="brand-icon"><i class="bi bi-bag-fill"></i></span>
            TokoKu
        </a>
        <form class="search-bar" action="{{ url_for('shop_index') }}" method="GET">
            <input type="text" name="search" placeholder="Cari produk yang kamu butuhkan..." value="{{ request.args.get('search', '') }}">
            <button type="submit"><i class="bi bi-search"></i></button>
        </form>
        <div class="header-actions">
            <a href="{{ url_for('shop_tracking') }}">
                <i class="bi bi-truck"></i><span class="d-none d-md-inline">Lacak Pesanan</span>
            </a>
            <a href="{{ url_for('shop_cart') }}">
                <i class="bi bi-cart3"></i>
                <span class="d-none d-md-inline">Keranjang</span>
                {% set cart_count = session.get('cart', {})|length %}
                {% if cart_count > 0 %}<span class="cart-badge">{{ cart_count }}</span>{% endif %}
            </a>
            <a href="{{ url_for('admin_login') }}" title="Admin">
                <i class="bi bi-person-badge"></i>
            </a>
        </div>
    </div>
</header>

<nav class="cat-nav">
    <div class="cat-nav-inner">
        <a href="{{ url_for('shop_index') }}" class="cat-chip {% if not request.args.get('kategori') %}active{% endif %}">
            <i class="bi bi-grid-fill"></i> Semua
        </a>
        {% for k in nav_kategori %}
        <a href="{{ url_for('shop_index', kategori=k.id) }}" class="cat-chip {% if request.args.get('kategori')|int == k.id %}active{% endif %}">{{ k.nama }}</a>
        {% endfor %}
    </div>
</nav>

<main class="container-main">
    {% with messages = get_flashed_messages(with_categories=true) %}
        {% for category, msg in messages %}
            <div class="flash-shop {{ category }}">{{ msg }}</div>
        {% endfor %}
    {% endwith %}

    {% block content %}{% endblock %}
</main>

<footer class="footer">
    <div class="footer-inner">
        <div>
            <h6><i class="bi bi-bag-fill"></i> TokoKu</h6>
            <p>Belanja kebutuhan harian Anda dengan mudah, cepat, dan terpercaya. Pengiriman ke seluruh Indonesia.</p>
        </div>
        <div>
            <h6>Belanja</h6>
            <ul>
                <li><a href="{{ url_for('shop_index') }}">Semua Produk</a></li>
                <li><a href="{{ url_for('shop_tracking') }}">Lacak Pesanan</a></li>
                <li><a href="{{ url_for('shop_cart') }}">Keranjang</a></li>
            </ul>
        </div>
        <div>
            <h6>Bantuan</h6>
            <ul>
                <li><a href="#">Cara Belanja</a></li>
                <li><a href="#">Pengiriman</a></li>
                <li><a href="#">FAQ</a></li>
            </ul>
        </div>
        <div>
            <h6>Hubungi Kami</h6>
            <ul>
                <li><i class="bi bi-whatsapp"></i> 0812-3456-7890</li>
                <li><i class="bi bi-envelope"></i> halo@tokoku.id</li>
                <li><i class="bi bi-geo-alt"></i> Surabaya, Indonesia</li>
            </ul>
        </div>
    </div>
    <div class="footer-bottom">
        © 2026 TokoKu. Semua hak dilindungi. | <a href="{{ url_for('admin_login') }}">Admin Panel</a>
    </div>
</footer>

<script src="https://cdn.jsdelivr.net/npm/bootstrap@5.3.2/dist/js/bootstrap.bundle.min.js"></script>
{% block scripts %}{% endblock %}
</body>
</html>
""",

    "shop_cart.html": r"""{% extends "public_base.html" %}
{% block title %}Keranjang Belanja{% endblock %}

{% block content %}
<div class="section-header">
    <h2><i class="bi bi-cart3"></i> Keranjang Belanja</h2>
</div>

{% if cart_items %}
<div class="row g-3">
    <div class="col-lg-8">
        <div class="page-card" style="padding: 0; overflow: hidden;">
            {% for item in cart_items %}
            <div style="padding: 16px; border-bottom: 1px solid var(--border); display: flex; gap: 16px; align-items: center;" class="cart-row">
                <div style="width: 80px; height: 80px; background: var(--bg); border-radius: 8px; overflow: hidden; flex-shrink: 0;">
                    {% if item.gambar_url %}
                        <img src="{{ item.gambar_url }}" alt="{{ item.nama }}" style="width: 100%; height: 100%; object-fit: cover;">
                    {% else %}
                        <div style="width: 100%; height: 100%; display: flex; align-items: center; justify-content: center; color: var(--primary); font-size: 32px;"><i class="bi bi-box-seam"></i></div>
                    {% endif %}
                </div>
                <div style="flex: 1;">
                    <a href="{{ url_for('shop_produk_detail', produk_id=item.id) }}" style="font-weight: 600; color: var(--text);">{{ item.nama }}</a>
                    <p style="margin: 4px 0 0; color: var(--muted); font-size: 13px;">{{ item.harga|rupiah }} / unit</p>
                </div>

                <form method="POST" action="{{ url_for('shop_update_cart', produk_id=item.id) }}" style="display: flex; align-items: center; gap: 8px;">
                    <div style="display: flex; align-items: center; border: 1px solid var(--border); border-radius: 6px; overflow: hidden;">
                        <button type="submit" name="action" value="dec" style="background: white; border: none; padding: 6px 10px; cursor: pointer;">−</button>
                        <span style="padding: 6px 12px; font-weight: 600; min-width: 40px; text-align: center;">{{ item.qty }}</span>
                        <button type="submit" name="action" value="inc" style="background: white; border: none; padding: 6px 10px; cursor: pointer;">+</button>
                    </div>
                </form>

                <div style="text-align: right; min-width: 110px;">
                    <p style="margin: 0; font-weight: 700; color: var(--accent-d);">{{ item.subtotal|rupiah }}</p>
                </div>

                <form method="POST" action="{{ url_for('shop_remove_from_cart', produk_id=item.id) }}">
                    <button type="submit" style="background: none; border: none; color: var(--danger); cursor: pointer; padding: 8px;" title="Hapus item">
                        <i class="bi bi-trash" style="font-size: 18px;"></i>
                    </button>
                </form>
            </div>
            {% endfor %}
        </div>

        <div style="margin-top: 12px;">
            <a href="{{ url_for('shop_index') }}" class="btn-outline-shop">
                <i class="bi bi-arrow-left"></i> Lanjut Belanja
            </a>
        </div>
    </div>

    <div class="col-lg-4">
        <div class="page-card" style="position: sticky; top: 80px;">
            <h6 style="font-weight: 700; margin-bottom: 16px;">Ringkasan Pesanan</h6>
            <div style="display: flex; justify-content: space-between; margin-bottom: 8px; font-size: 14px;">
                <span style="color: var(--muted);">Subtotal ({{ cart_items|length }} item)</span>
                <span>{{ total|rupiah }}</span>
            </div>
            <div style="display: flex; justify-content: space-between; margin-bottom: 16px; font-size: 14px;">
                <span style="color: var(--muted);">Ongkos Kirim</span>
                <span style="color: var(--success); font-weight: 600;">GRATIS</span>
            </div>
            <hr>
            <div style="display: flex; justify-content: space-between; margin-bottom: 20px;">
                <strong>Total Bayar</strong>
                <strong style="color: var(--accent-d); font-size: 22px;">{{ total|rupiah }}</strong>
            </div>
            <a href="{{ url_for('shop_checkout') }}" class="btn-accent-shop" style="width: 100%; justify-content: center;">
                <i class="bi bi-bag-check"></i> Checkout Sekarang
            </a>
            <p style="font-size: 11px; color: var(--muted); margin: 12px 0 0; text-align: center;">
                <i class="bi bi-shield-check"></i> Transaksi aman & terpercaya
            </p>
        </div>
    </div>
</div>
{% else %}
<div class="page-card" style="text-align: center; padding: 80px 24px;">
    <i class="bi bi-cart-x" style="font-size: 96px; color: var(--muted); margin-bottom: 16px; display: block;"></i>
    <h4>Keranjang Anda kosong</h4>
    <p style="color: var(--muted); margin-bottom: 24px;">Yuk, mulai belanja produk pilihan kami!</p>
    <a href="{{ url_for('shop_index') }}" class="btn-primary-shop">
        <i class="bi bi-shop"></i> Mulai Belanja
    </a>
</div>
{% endif %}
{% endblock %}
""",

    "shop_checkout.html": r"""{% extends "public_base.html" %}
{% block title %}Checkout{% endblock %}

{% block content %}
<div class="section-header">
    <h2><i class="bi bi-bag-check"></i> Checkout</h2>
</div>

<form method="POST" action="{{ url_for('shop_checkout') }}">
    <div class="row g-3">
        <div class="col-lg-7">
            <div class="page-card">
                <h6 style="font-weight: 700; margin-bottom: 16px;"><i class="bi bi-person-fill" style="color: var(--primary);"></i> Data Penerima</h6>
                <div class="row g-3">
                    <div class="col-md-12">
                        <label class="form-label-shop">Nama Lengkap *</label>
                        <input type="text" name="nama" class="form-input" required placeholder="contoh: Budi Santoso">
                    </div>
                    <div class="col-md-6">
                        <label class="form-label-shop">Nomor Telepon *</label>
                        <input type="tel" name="telepon" class="form-input" required placeholder="08123456789">
                    </div>
                    <div class="col-md-6">
                        <label class="form-label-shop">Email (opsional)</label>
                        <input type="email" name="email" class="form-input" placeholder="email@contoh.com">
                    </div>
                    <div class="col-md-12">
                        <label class="form-label-shop">Alamat Lengkap *</label>
                        <textarea name="alamat" rows="3" class="form-input" required placeholder="Jl. Contoh No. 123, RT/RW, Kelurahan, Kecamatan, Kota, Provinsi"></textarea>
                    </div>
                    <div class="col-md-12">
                        <label class="form-label-shop">Catatan (opsional)</label>
                        <input type="text" name="catatan" class="form-input" placeholder="Misal: tolong dibungkus rapi">
                    </div>
                </div>
            </div>

            <div class="page-card" style="margin-top: 16px;">
                <h6 style="font-weight: 700; margin-bottom: 16px;"><i class="bi bi-credit-card" style="color: var(--primary);"></i> Metode Pembayaran</h6>
                <div style="display: grid; gap: 8px;">
                    <label style="display: flex; align-items: center; padding: 12px; border: 1.5px solid var(--primary); border-radius: 8px; cursor: pointer; background: var(--primary-l);">
                        <input type="radio" name="payment" value="transfer" checked style="margin-right: 12px;">
                        <i class="bi bi-bank" style="font-size: 24px; margin-right: 12px; color: var(--primary);"></i>
                        <div>
                            <strong>Transfer Bank</strong>
                            <p style="margin: 0; font-size: 12px; color: var(--muted);">BCA, Mandiri, BNI, BRI</p>
                        </div>
                    </label>
                    <label style="display: flex; align-items: center; padding: 12px; border: 1.5px solid var(--border); border-radius: 8px; cursor: pointer;">
                        <input type="radio" name="payment" value="cod" style="margin-right: 12px;">
                        <i class="bi bi-cash" style="font-size: 24px; margin-right: 12px; color: var(--accent);"></i>
                        <div>
                            <strong>Bayar di Tempat (COD)</strong>
                            <p style="margin: 0; font-size: 12px; color: var(--muted);">Bayar saat barang diterima</p>
                        </div>
                    </label>
                </div>
            </div>
        </div>

        <div class="col-lg-5">
            <div class="page-card" style="position: sticky; top: 80px;">
                <h6 style="font-weight: 700; margin-bottom: 16px;">Pesanan Anda</h6>
                <div style="max-height: 250px; overflow-y: auto; margin-bottom: 16px;">
                    {% for item in cart_items %}
                    <div style="display: flex; gap: 10px; padding: 8px 0; border-bottom: 1px solid var(--border);">
                        <div style="width: 50px; height: 50px; background: var(--bg); border-radius: 6px; overflow: hidden; flex-shrink: 0;">
                            {% if item.gambar_url %}<img src="{{ item.gambar_url }}" style="width: 100%; height: 100%; object-fit: cover;">{% endif %}
                        </div>
                        <div style="flex: 1; font-size: 13px;">
                            <strong>{{ item.nama }}</strong>
                            <p style="margin: 2px 0 0; color: var(--muted);">{{ item.qty }} × {{ item.harga|rupiah }}</p>
                        </div>
                        <div style="font-weight: 700; font-size: 13px;">{{ item.subtotal|rupiah }}</div>
                    </div>
                    {% endfor %}
                </div>

                <div style="display: flex; justify-content: space-between; margin-bottom: 8px; font-size: 14px;">
                    <span style="color: var(--muted);">Subtotal</span>
                    <span>{{ total|rupiah }}</span>
                </div>
                <div style="display: flex; justify-content: space-between; margin-bottom: 16px; font-size: 14px;">
                    <span style="color: var(--muted);">Ongkos Kirim</span>
                    <span style="color: var(--success); font-weight: 600;">GRATIS</span>
                </div>
                <hr>
                <div style="display: flex; justify-content: space-between; margin-bottom: 20px;">
                    <strong>Total Pembayaran</strong>
                    <strong style="color: var(--accent-d); font-size: 22px;">{{ total|rupiah }}</strong>
                </div>

                <button type="submit" class="btn-accent-shop" style="width: 100%; justify-content: center; padding: 14px;">
                    <i class="bi bi-check-circle"></i> Buat Pesanan
                </button>
                <p style="font-size: 11px; color: var(--muted); margin: 12px 0 0; text-align: center;">
                    Dengan checkout, Anda menyetujui Syarat & Ketentuan TokoKu
                </p>
            </div>
        </div>
    </div>
</form>
{% endblock %}
""",

    "shop_index.html": r"""{% extends "public_base.html" %}
{% block title %}TokoKu{% endblock %}

{% block content %}
{% if not request.args.get('search') and not request.args.get('kategori') %}
<div class="hero">
    <div style="position: relative;">
        <span class="badge-promo">⚡ Promo Spesial</span>
        <h1>Belanja Mudah,<br>Hemat Setiap Hari!</h1>
        <p>Ribuan produk berkualitas dengan harga terbaik. Pesan sekarang, langsung dikirim ke rumah Anda.</p>
        <a href="#products" class="btn-cta">
            <i class="bi bi-cart-plus"></i> Mulai Belanja
        </a>
    </div>
</div>

<div class="features-strip">
    <div class="feature-item">
        <div class="feature-icon"><i class="bi bi-truck"></i></div>
        <div>
            <h6>Pengiriman Cepat</h6>
            <p>Same day delivery</p>
        </div>
    </div>
    <div class="feature-item">
        <div class="feature-icon"><i class="bi bi-shield-check"></i></div>
        <div>
            <h6>100% Original</h6>
            <p>Produk terjamin asli</p>
        </div>
    </div>
    <div class="feature-item">
        <div class="feature-icon"><i class="bi bi-cash-coin"></i></div>
        <div>
            <h6>Harga Terbaik</h6>
            <p>Pasti lebih hemat</p>
        </div>
    </div>
    <div class="feature-item">
        <div class="feature-icon"><i class="bi bi-headset"></i></div>
        <div>
            <h6>CS Responsif</h6>
            <p>Siap melayani 24/7</p>
        </div>
    </div>
</div>
{% endif %}

<div id="products">
    <div class="section-header">
        <h2>
            {% if request.args.get('search') %}
                <i class="bi bi-search"></i> Hasil: "{{ request.args.get('search') }}"
            {% elif selected_kategori_nama %}
                <i class="bi bi-tag-fill"></i> Kategori: {{ selected_kategori_nama }}
            {% else %}
                <i class="bi bi-fire"></i> Produk Pilihan
            {% endif %}
        </h2>
        <span style="color: var(--muted); font-size: 14px;">{{ produk_list|length }} produk</span>
    </div>

    {% if produk_list %}
    <div class="product-grid">
        {% for p in produk_list %}
        <a href="{{ url_for('shop_produk_detail', produk_id=p.id) }}" class="product-card">
            <div class="product-image">
                {% if p.stok <= 0 %}
                    <span class="product-badge sold-out">Habis</span>
                {% elif p.stok <= 10 %}
                    <span class="product-badge">Stok Terbatas</span>
                {% endif %}
                {% if p.gambar_url %}
                    <img src="{{ p.gambar_url }}" alt="{{ p.nama }}" loading="lazy" onerror="this.style.display='none'; this.parentNode.innerHTML += '<div class=&quot;product-image-placeholder&quot;><i class=&quot;bi bi-box-seam&quot;></i></div>';">
                {% else %}
                    <div class="product-image-placeholder"><i class="bi bi-box-seam"></i></div>
                {% endif %}
            </div>
            <div class="product-info">
                <p class="product-name">{{ p.nama }}</p>
                <p class="product-price">{{ p.harga|rupiah }}</p>
                <div class="product-meta">
                    {% if p.kategori_nama %}<span class="cat-tag">{{ p.kategori_nama }}</span>{% endif %}
                    <span><i class="bi bi-box"></i> Stok: {{ p.stok }}</span>
                </div>
            </div>
        </a>
        {% endfor %}
    </div>
    {% else %}
    <div class="page-card" style="text-align: center; padding: 60px 24px;">
        <i class="bi bi-search" style="font-size: 64px; color: var(--muted); margin-bottom: 16px; display: block;"></i>
        <h4>Produk tidak ditemukan</h4>
        <p style="color: var(--muted);">Coba kata kunci lain atau lihat semua produk kami.</p>
        <a href="{{ url_for('shop_index') }}" class="btn-primary-shop"><i class="bi bi-arrow-left"></i> Kembali ke Beranda</a>
    </div>
    {% endif %}
</div>
{% endblock %}
""",

    "shop_order_success.html": r"""{% extends "public_base.html" %}
{% block title %}Pesanan Berhasil{% endblock %}

{% block content %}
<div class="page-card" style="text-align: center; padding: 60px 24px; max-width: 600px; margin: 0 auto;">
    <div style="width: 100px; height: 100px; background: var(--primary-l); border-radius: 50%; display: flex; align-items: center; justify-content: center; margin: 0 auto 20px;">
        <i class="bi bi-check-lg" style="font-size: 60px; color: var(--primary);"></i>
    </div>
    <h2 style="font-weight: 800; margin-bottom: 8px;">Pesanan Berhasil Dibuat! 🎉</h2>
    <p style="color: var(--muted); margin-bottom: 24px;">Terima kasih telah berbelanja di TokoKu. Pesanan Anda sedang kami proses.</p>

    <div style="background: linear-gradient(135deg, var(--primary) 0%, var(--primary-d) 100%); color: white; border-radius: 12px; padding: 24px; margin-bottom: 24px;">
        <p style="margin: 0 0 4px; font-size: 12px; opacity: 0.8; text-transform: uppercase; letter-spacing: 1px;">Nomor Pesanan</p>
        <p style="margin: 0; font-size: 36px; font-weight: 800; letter-spacing: 2px;">#{{ pesanan_id }}</p>
        <p style="margin: 12px 0 0; font-size: 13px; opacity: 0.9;">Simpan nomor ini untuk melacak pesanan Anda</p>
    </div>

    <div style="background: var(--bg); border-radius: 12px; padding: 20px; margin-bottom: 24px; text-align: left;">
        <p style="margin: 0 0 8px; font-size: 14px;"><strong>📦 Status:</strong> <span class="badge-status-shop bs-pending">Menunggu Pembayaran</span></p>
        <p style="margin: 0 0 8px; font-size: 14px;"><strong>💰 Total:</strong> {{ total|rupiah }}</p>
        <p style="margin: 0; font-size: 14px;"><strong>📍 Dikirim ke:</strong> {{ nama }}</p>
    </div>

    <p style="font-size: 14px; color: var(--muted); margin-bottom: 24px;">
        <i class="bi bi-info-circle"></i> Tim kami akan menghubungi Anda melalui WhatsApp untuk konfirmasi pembayaran.
    </p>

    <div style="display: flex; gap: 12px; justify-content: center; flex-wrap: wrap;">
        <a href="{{ url_for('shop_tracking', kode=pesanan_id) }}" class="btn-primary-shop">
            <i class="bi bi-truck"></i> Lacak Pesanan
        </a>
        <a href="{{ url_for('shop_index') }}" class="btn-outline-shop">
            <i class="bi bi-shop"></i> Belanja Lagi
        </a>
    </div>
</div>
{% endblock %}
""",

    "shop_produk_detail.html": r"""{% extends "public_base.html" %}
{% block title %}{{ produk.nama }}{% endblock %}

{% block content %}
<nav style="margin-bottom: 16px; font-size: 13px; color: var(--muted);">
    <a href="{{ url_for('shop_index') }}">Beranda</a> /
    {% if produk.kategori_nama %}<a href="{{ url_for('shop_index', kategori=produk.kategori_id) }}">{{ produk.kategori_nama }}</a> /{% endif %}
    <span style="color: var(--text);">{{ produk.nama }}</span>
</nav>

<div class="page-card">
    <div class="row g-4">
        <div class="col-md-5">
            <div style="background: var(--bg); border-radius: 12px; overflow: hidden; aspect-ratio: 1;">
                {% if produk.gambar_url %}
                    <img src="{{ produk.gambar_url }}" alt="{{ produk.nama }}" style="width: 100%; height: 100%; object-fit: cover;" onerror="this.outerHTML='<div style=&quot;width:100%;height:100%;display:flex;align-items:center;justify-content:center;background:linear-gradient(135deg,#e8f5e9,#c8e6c9);color:var(--primary);font-size:96px;&quot;><i class=&quot;bi bi-box-seam&quot;></i></div>'">
                {% else %}
                    <div style="width:100%;height:100%;display:flex;align-items:center;justify-content:center;background:linear-gradient(135deg,#e8f5e9,#c8e6c9);color:var(--primary);font-size:96px;"><i class="bi bi-box-seam"></i></div>
                {% endif %}
            </div>
        </div>
        <div class="col-md-7">
            {% if produk.kategori_nama %}
            <span style="background: var(--primary-l); color: var(--primary); padding: 4px 10px; border-radius: 4px; font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.5px;">{{ produk.kategori_nama }}</span>
            {% endif %}
            <h1 style="font-size: 28px; font-weight: 800; margin: 12px 0 8px;">{{ produk.nama }}</h1>

            <div style="background: var(--accent-l); padding: 16px; border-radius: 10px; margin: 16px 0;">
                <p style="font-size: 12px; color: var(--accent-d); margin: 0; font-weight: 600; text-transform: uppercase; letter-spacing: 0.5px;">Harga Spesial</p>
                <p style="font-size: 36px; font-weight: 800; color: var(--accent-d); margin: 4px 0 0;">{{ produk.harga|rupiah }}</p>
            </div>

            <div style="display: flex; gap: 12px; margin-bottom: 20px; font-size: 14px;">
                <div style="display: flex; align-items: center; gap: 6px;">
                    <i class="bi bi-box-seam" style="color: var(--primary);"></i>
                    <span><strong>Stok:</strong> {{ produk.stok }} unit</span>
                </div>
                {% if produk.stok > 0 %}
                    <span class="badge-status-shop bs-selesai">Tersedia</span>
                {% else %}
                    <span class="badge-status-shop bs-dibatalkan">Habis</span>
                {% endif %}
            </div>

            {% if produk.deskripsi %}
            <div style="margin-bottom: 24px;">
                <h6 style="font-weight: 700; margin-bottom: 8px;">Deskripsi Produk</h6>
                <p style="color: var(--muted); line-height: 1.6;">{{ produk.deskripsi }}</p>
            </div>
            {% endif %}

            {% if produk.stok > 0 %}
            <form method="POST" action="{{ url_for('shop_add_to_cart', produk_id=produk.id) }}" style="display: flex; gap: 12px; align-items: center; flex-wrap: wrap;">
                <div style="display: flex; align-items: center; border: 1px solid var(--border); border-radius: 8px; overflow: hidden;">
                    <button type="button" onclick="changeQty(-1)" style="background: white; border: none; padding: 10px 14px; font-size: 16px; cursor: pointer;">−</button>
                    <input type="number" name="qty" id="qty-input" value="1" min="1" max="{{ produk.stok }}" style="width: 60px; text-align: center; border: none; border-left: 1px solid var(--border); border-right: 1px solid var(--border); padding: 10px; font-weight: 600; outline: none;">
                    <button type="button" onclick="changeQty(1)" style="background: white; border: none; padding: 10px 14px; font-size: 16px; cursor: pointer;">+</button>
                </div>
                <button type="submit" class="btn-primary-shop">
                    <i class="bi bi-cart-plus"></i> Tambah ke Keranjang
                </button>
                <button type="submit" name="buy_now" value="1" class="btn-accent-shop">
                    <i class="bi bi-lightning-fill"></i> Beli Sekarang
                </button>
            </form>
            {% else %}
            <button class="btn-primary-shop" disabled style="background: var(--muted); cursor: not-allowed;">
                <i class="bi bi-x-circle"></i> Stok Habis
            </button>
            {% endif %}
        </div>
    </div>
</div>

<div class="page-card" style="margin-top: 16px;">
    <h6 style="font-weight: 700; margin-bottom: 16px;"><i class="bi bi-shield-check" style="color: var(--primary);"></i> Garansi & Layanan</h6>
    <div class="row g-3">
        <div class="col-md-4 d-flex gap-2">
            <i class="bi bi-truck" style="font-size: 24px; color: var(--primary);"></i>
            <div>
                <strong style="font-size: 13px;">Pengiriman Cepat</strong>
                <p style="font-size: 12px; color: var(--muted); margin: 0;">Diproses hari yang sama</p>
            </div>
        </div>
        <div class="col-md-4 d-flex gap-2">
            <i class="bi bi-arrow-counterclockwise" style="font-size: 24px; color: var(--primary);"></i>
            <div>
                <strong style="font-size: 13px;">Garansi Return</strong>
                <p style="font-size: 12px; color: var(--muted); margin: 0;">7 hari uang kembali</p>
            </div>
        </div>
        <div class="col-md-4 d-flex gap-2">
            <i class="bi bi-credit-card-2-front" style="font-size: 24px; color: var(--primary);"></i>
            <div>
                <strong style="font-size: 13px;">Pembayaran Aman</strong>
                <p style="font-size: 12px; color: var(--muted); margin: 0;">Transfer / COD</p>
            </div>
        </div>
    </div>
</div>
{% endblock %}

{% block scripts %}
<script>
function changeQty(delta) {
    const input = document.getElementById('qty-input');
    const max = parseInt(input.max);
    let val = parseInt(input.value) + delta;
    if (val < 1) val = 1;
    if (val > max) val = max;
    input.value = val;
}
</script>
{% endblock %}
""",

    "shop_tracking.html": r"""{% extends "public_base.html" %}
{% block title %}Lacak Pesanan{% endblock %}

{% block content %}
<div class="section-header">
    <h2><i class="bi bi-truck"></i> Lacak Pesanan</h2>
</div>

<div class="page-card" style="max-width: 600px;">
    <p style="color: var(--muted); margin-bottom: 16px;">Masukkan nomor pesanan Anda untuk melihat status pengiriman.</p>
    <form method="GET" action="{{ url_for('shop_tracking') }}" style="display: flex; gap: 8px;">
        <input type="text" name="kode" value="{{ kode or '' }}" placeholder="Contoh: 1" class="form-input" required>
        <button type="submit" class="btn-primary-shop"><i class="bi bi-search"></i> Cari</button>
    </form>
</div>

{% if pesanan %}
<div style="max-width: 800px; margin-top: 16px;">
    <div class="page-card">
        <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; margin-bottom: 16px;">
            <div>
                <p style="margin: 0; color: var(--muted); font-size: 13px;">Nomor Pesanan</p>
                <h4 style="margin: 0; font-weight: 800;">#{{ pesanan.id }}</h4>
            </div>
            <span class="badge-status-shop bs-{{ pesanan.status }}" style="font-size: 13px; padding: 8px 16px;">{{ pesanan.status }}</span>
        </div>

        {# Timeline status #}
        {% set status_order = ['pending', 'diproses', 'dikirim', 'selesai'] %}
        {% set current_idx = status_order.index(pesanan.status) if pesanan.status in status_order else -1 %}
        {% if pesanan.status != 'dibatalkan' %}
        <div style="display: flex; justify-content: space-between; align-items: center; margin: 24px 0; position: relative;">
            <div style="position: absolute; top: 16px; left: 16px; right: 16px; height: 2px; background: var(--border); z-index: 1;"></div>
            <div style="position: absolute; top: 16px; left: 16px; height: 2px; background: var(--primary); z-index: 2; transition: width 0.5s; width: calc({{ (current_idx / 3 * 100)|round }}% - 32px);"></div>

            {% for s in status_order %}
            {% set idx = loop.index0 %}
            <div style="text-align: center; position: relative; z-index: 3; flex: 1;">
                <div style="width: 36px; height: 36px; border-radius: 50%; margin: 0 auto; display: flex; align-items: center; justify-content: center; background: {% if idx <= current_idx %}var(--primary){% else %}white{% endif %}; color: {% if idx <= current_idx %}white{% else %}var(--muted){% endif %}; border: 2px solid {% if idx <= current_idx %}var(--primary){% else %}var(--border){% endif %};">
                    {% if idx < current_idx %}<i class="bi bi-check-lg"></i>
                    {% elif idx == current_idx %}<i class="bi bi-circle-fill" style="font-size: 12px;"></i>
                    {% else %}{{ idx + 1 }}{% endif %}
                </div>
                <p style="margin: 6px 0 0; font-size: 11px; font-weight: 600; color: {% if idx <= current_idx %}var(--text){% else %}var(--muted){% endif %}; text-transform: uppercase; letter-spacing: 0.5px;">{{ s }}</p>
            </div>
            {% endfor %}
        </div>
        {% else %}
        <div style="background: #ffebee; padding: 16px; border-radius: 8px; text-align: center; color: #c62828; margin: 24px 0;">
            <i class="bi bi-x-circle" style="font-size: 32px;"></i>
            <p style="margin: 8px 0 0; font-weight: 600;">Pesanan ini telah dibatalkan</p>
        </div>
        {% endif %}

        <hr>

        <div class="row g-3" style="margin-top: 8px;">
            <div class="col-md-6">
                <p style="margin: 0; color: var(--muted); font-size: 12px;">Tanggal Pesanan</p>
                <p style="margin: 0; font-weight: 600;">{{ pesanan.tanggal|tgl_id }}</p>
            </div>
            <div class="col-md-6">
                <p style="margin: 0; color: var(--muted); font-size: 12px;">Penerima</p>
                <p style="margin: 0; font-weight: 600;">{{ pesanan.pelanggan_nama }}</p>
            </div>
            {% if pesanan.pelanggan_alamat %}
            <div class="col-md-12">
                <p style="margin: 0; color: var(--muted); font-size: 12px;">Alamat Pengiriman</p>
                <p style="margin: 0;">{{ pesanan.pelanggan_alamat }}</p>
            </div>
            {% endif %}
        </div>
    </div>

    <div class="page-card" style="margin-top: 16px;">
        <h6 style="font-weight: 700; margin-bottom: 16px;">Detail Pesanan</h6>
        {% for d in detail %}
        <div style="display: flex; gap: 12px; padding: 8px 0; border-bottom: 1px solid var(--border);">
            <div style="flex: 1;">
                <strong>{{ d.produk_nama }}</strong>
                <p style="margin: 2px 0 0; color: var(--muted); font-size: 13px;">{{ d.qty }} × {{ d.harga_satuan|rupiah }}</p>
            </div>
            <div style="font-weight: 700;">{{ d.subtotal|rupiah }}</div>
        </div>
        {% endfor %}

        <div style="display: flex; justify-content: space-between; margin-top: 16px; padding-top: 16px; border-top: 2px solid var(--text);">
            <strong>Total</strong>
            <strong style="color: var(--accent-d); font-size: 20px;">{{ pesanan.total|rupiah }}</strong>
        </div>
    </div>
</div>
{% elif kode %}
<div class="page-card" style="margin-top: 16px; text-align: center; padding: 40px 24px;">
    <i class="bi bi-search" style="font-size: 64px; color: var(--muted); margin-bottom: 16px; display: block;"></i>
    <h5>Pesanan tidak ditemukan</h5>
    <p style="color: var(--muted);">Pastikan nomor pesanan yang Anda masukkan benar.</p>
</div>
{% endif %}
{% endblock %}
""",

}
app.jinja_loader = DictLoader(TEMPLATES)


# =============================================================================
# MAIN
# =============================================================================
if __name__ == '__main__':
    print("Inisialisasi database...")
    db.init_database()
    print("Database siap. Menjalankan server Flask...")
    print("=" * 60)
    print("  🛒 STOREFRONT:  http://localhost:5000/")
    print("  🔐 ADMIN PANEL: http://localhost:5000/admin")
    print("  Login admin -> username: admin | password: admin123")
    print("=" * 60)
    app.run(host='0.0.0.0', port=5000, debug=True)