"""
database.py
Modul koneksi & operasi database MySQL untuk Sistem Pemesanan Produk.

Berisi:
- Konfigurasi koneksi MySQL
- Inisialisasi schema (CREATE TABLE)
- Seeding data awal (admin default + sample produk)
- Fungsi helper query untuk semua entitas
"""

import os
import pymysql
from pymysql.cursors import DictCursor
from werkzeug.security import generate_password_hash

# =============================================================================
# KONFIGURASI KONEKSI
# =============================================================================
# Bisa di-override lewat environment variable (berguna untuk Colab vs PyCharm)
# - Di Colab: MySQL diinstal lokal, host = 'localhost', user = 'root', password = ''
# - Di PyCharm/XAMPP: biasanya host = 'localhost', user = 'root', password = '' juga
DB_CONFIG = {
    'host':     os.getenv('DB_HOST', 'localhost'),
    'user':     os.getenv('DB_USER', 'root'),
    'password': os.getenv('DB_PASSWORD', ''),
    'database': os.getenv('DB_NAME', 'pemesanan_db'),
    'charset':  'utf8mb4',
    'cursorclass': DictCursor,
    'autocommit': False,
}


def get_connection():
    """Buka koneksi baru ke MySQL. Caller wajib menutupnya."""
    return pymysql.connect(**DB_CONFIG)


def get_server_connection():
    """Koneksi ke MySQL TANPA memilih database (untuk CREATE DATABASE)."""
    cfg = DB_CONFIG.copy()
    cfg.pop('database', None)
    return pymysql.connect(**cfg)


# =============================================================================
# INISIALISASI DATABASE & SCHEMA
# =============================================================================
def init_database():
    """
    Membuat database (jika belum ada) lalu membuat seluruh tabel.
    Aman dipanggil berkali-kali (IF NOT EXISTS).
    """
    # 1) Buat database jika belum ada
    conn = get_server_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"CREATE DATABASE IF NOT EXISTS {DB_CONFIG['database']} "
                f"CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
        conn.commit()
    finally:
        conn.close()

    # 2) Buat semua tabel
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            # Tabel admin (untuk login)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS admin (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    username VARCHAR(50) NOT NULL UNIQUE,
                    password_hash VARCHAR(255) NOT NULL,
                    nama_lengkap VARCHAR(100) NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """)

            # Tabel kategori
            cur.execute("""
                CREATE TABLE IF NOT EXISTS kategori (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    nama VARCHAR(50) NOT NULL UNIQUE
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """)

            # Tabel produk
            cur.execute("""
                CREATE TABLE IF NOT EXISTS produk (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    nama VARCHAR(100) NOT NULL,
                    deskripsi TEXT,
                    harga DECIMAL(12,2) NOT NULL,
                    stok INT NOT NULL DEFAULT 0,
                    kategori_id INT,
                    gambar_url VARCHAR(500),
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (kategori_id) REFERENCES kategori(id) ON DELETE SET NULL
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """)
            # Tambahkan kolom gambar_url jika tabel sudah ada tanpa kolom ini
            cur.execute("""
                SELECT COUNT(*) AS c FROM information_schema.columns
                WHERE table_schema=%s AND table_name='produk' AND column_name='gambar_url'
            """, (DB_CONFIG['database'],))
            if cur.fetchone()['c'] == 0:
                cur.execute("ALTER TABLE produk ADD COLUMN gambar_url VARCHAR(500)")

            # Tabel pelanggan
            cur.execute("""
                CREATE TABLE IF NOT EXISTS pelanggan (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    nama VARCHAR(100) NOT NULL,
                    email VARCHAR(100),
                    telepon VARCHAR(20),
                    alamat TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """)

            # Tabel pesanan
            cur.execute("""
                CREATE TABLE IF NOT EXISTS pesanan (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    pelanggan_id INT NOT NULL,
                    tanggal DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    status ENUM('pending', 'diproses', 'dikirim', 'selesai', 'dibatalkan')
                        NOT NULL DEFAULT 'pending',
                    total DECIMAL(12,2) NOT NULL DEFAULT 0,
                    catatan TEXT,
                    FOREIGN KEY (pelanggan_id) REFERENCES pelanggan(id) ON DELETE CASCADE
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """)

            # Tabel detail_pesanan (item per pesanan)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS detail_pesanan (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    pesanan_id INT NOT NULL,
                    produk_id INT NOT NULL,
                    qty INT NOT NULL,
                    harga_satuan DECIMAL(12,2) NOT NULL,
                    subtotal DECIMAL(12,2) NOT NULL,
                    FOREIGN KEY (pesanan_id) REFERENCES pesanan(id) ON DELETE CASCADE,
                    FOREIGN KEY (produk_id) REFERENCES produk(id) ON DELETE RESTRICT
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """)
        conn.commit()
    finally:
        conn.close()

    # 3) Seed data awal
    seed_initial_data()


def seed_initial_data():
    """Isi data awal: admin default + beberapa kategori + sample produk."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            # Admin default: admin / admin123
            cur.execute("SELECT COUNT(*) AS c FROM admin")
            if cur.fetchone()['c'] == 0:
                cur.execute(
                    "INSERT INTO admin (username, password_hash, nama_lengkap) "
                    "VALUES (%s, %s, %s)",
                    ('admin', generate_password_hash('admin123'), 'Administrator')
                )

            # Kategori awal
            cur.execute("SELECT COUNT(*) AS c FROM kategori")
            if cur.fetchone()['c'] == 0:
                cur.executemany(
                    "INSERT INTO kategori (nama) VALUES (%s)",
                    [('Makanan',), ('Minuman',), ('Elektronik',), ('Pakaian',), ('Lainnya',)]
                )

            # Sample produk
            cur.execute("SELECT COUNT(*) AS c FROM produk")
            if cur.fetchone()['c'] == 0:
                cur.executemany(
                    "INSERT INTO produk (nama, deskripsi, harga, stok, kategori_id, gambar_url) "
                    "VALUES (%s, %s, %s, %s, %s, %s)",
                    [
                        ('Indomie Goreng Spesial', 'Mie instan rasa original dengan bumbu lengkap, cocok untuk sarapan atau makan malam.', 3500,   100, 1, 'https://images.unsplash.com/photo-1612929633738-8fe44f7ec841?w=400'),
                        ('Aqua Botol 600ml',       'Air mineral murni dari pegunungan, kemasan botol praktis untuk dibawa kemana saja.', 4000,  200, 2, 'https://images.unsplash.com/photo-1564419320461-6870880221ad?w=400'),
                        ('Kopi Kapal Api Sachet',  'Kopi sachet 25g dengan aroma khas, nikmati kelezatan kopi kapan saja.', 2500, 150, 2, 'https://images.unsplash.com/photo-1495474472287-4d71bcdd2085?w=400'),
                        ('Headset Bluetooth Pro',  'Headset wireless v5.0 dengan noise cancelling, baterai tahan 20 jam.', 180000, 25, 3, 'https://images.unsplash.com/photo-1505740420928-5e560c06d30e?w=400'),
                        ('Kaos Polos Premium',     'Kaos cotton combed 30s, nyaman dipakai sehari-hari, tersedia berbagai warna.', 65000,  40, 4, 'https://images.unsplash.com/photo-1521572163474-6864f9cf17ab?w=400'),
                        ('Beras Premium 5kg',      'Beras pulen kualitas premium, cocok untuk konsumsi sehari-hari keluarga.', 75000, 60, 1, 'https://images.unsplash.com/photo-1586201375761-83865001e31c?w=400'),
                        ('Teh Botol Sosro 350ml',  'Teh melati dalam kemasan praktis, segar dan nikmat.', 5000, 120, 2, 'https://images.unsplash.com/photo-1556679343-c7306c1976bc?w=400'),
                        ('Powerbank 10000mAh',     'Powerbank fast charging dengan dual USB output, slim dan ringan.', 150000, 30, 3, 'https://images.unsplash.com/photo-1609592373991-25cce39bb6b5?w=400'),
                    ]
                )

            # Sample pelanggan
            cur.execute("SELECT COUNT(*) AS c FROM pelanggan")
            if cur.fetchone()['c'] == 0:
                cur.executemany(
                    "INSERT INTO pelanggan (nama, email, telepon, alamat) "
                    "VALUES (%s, %s, %s, %s)",
                    [
                        ('Budi Santoso',  'budi@mail.com',  '081234567890', 'Jl. Merdeka No. 1, Surabaya'),
                        ('Siti Rahayu',   'siti@mail.com',  '081298765432', 'Jl. Pahlawan No. 10, Surabaya'),
                        ('Andi Pratama',  'andi@mail.com',  '085712345678', 'Jl. Diponegoro No. 5, Sidoarjo'),
                    ]
                )
        conn.commit()
    finally:
        conn.close()


# =============================================================================
# QUERY HELPERS — ADMIN / AUTH
# =============================================================================
def get_admin_by_username(username):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM admin WHERE username = %s", (username,))
            return cur.fetchone()
    finally:
        conn.close()


# =============================================================================
# QUERY HELPERS — KATEGORI
# =============================================================================
def get_all_kategori():
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM kategori ORDER BY nama")
            return cur.fetchall()
    finally:
        conn.close()


# =============================================================================
# QUERY HELPERS — PRODUK
# =============================================================================
def get_produk_featured(limit=8):
    """Produk pilihan untuk homepage storefront."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT p.*, k.nama AS kategori_nama
                FROM produk p
                LEFT JOIN kategori k ON p.kategori_id = k.id
                WHERE p.stok > 0
                ORDER BY p.id DESC
                LIMIT %s
            """, (limit,))
            return cur.fetchall()
    finally:
        conn.close()


def get_all_produk(search=None, kategori_id=None):
    """List produk dengan filter optional (search by nama, filter by kategori)."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            sql = """
                SELECT p.*, k.nama AS kategori_nama
                FROM produk p
                LEFT JOIN kategori k ON p.kategori_id = k.id
                WHERE 1=1
            """
            params = []
            if search:
                sql += " AND p.nama LIKE %s"
                params.append(f"%{search}%")
            if kategori_id:
                sql += " AND p.kategori_id = %s"
                params.append(kategori_id)
            sql += " ORDER BY p.id DESC"
            cur.execute(sql, params)
            return cur.fetchall()
    finally:
        conn.close()


def get_produk_by_id(produk_id):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT p.*, k.nama AS kategori_nama
                FROM produk p
                LEFT JOIN kategori k ON p.kategori_id = k.id
                WHERE p.id = %s
            """, (produk_id,))
            return cur.fetchone()
    finally:
        conn.close()


def create_produk(nama, deskripsi, harga, stok, kategori_id, gambar_url=None):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO produk (nama, deskripsi, harga, stok, kategori_id, gambar_url)
                VALUES (%s, %s, %s, %s, %s, %s)
            """, (nama, deskripsi, harga, stok, kategori_id or None, gambar_url or None))
        conn.commit()
    finally:
        conn.close()


def update_produk(produk_id, nama, deskripsi, harga, stok, kategori_id, gambar_url=None):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE produk
                SET nama=%s, deskripsi=%s, harga=%s, stok=%s, kategori_id=%s, gambar_url=%s
                WHERE id=%s
            """, (nama, deskripsi, harga, stok, kategori_id or None, gambar_url or None, produk_id))
        conn.commit()
    finally:
        conn.close()


def delete_produk(produk_id):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM produk WHERE id = %s", (produk_id,))
        conn.commit()
    finally:
        conn.close()


# =============================================================================
# QUERY HELPERS — PELANGGAN
# =============================================================================
def get_all_pelanggan(search=None):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            if search:
                cur.execute(
                    "SELECT * FROM pelanggan WHERE nama LIKE %s OR email LIKE %s "
                    "ORDER BY id DESC",
                    (f"%{search}%", f"%{search}%")
                )
            else:
                cur.execute("SELECT * FROM pelanggan ORDER BY id DESC")
            return cur.fetchall()
    finally:
        conn.close()


def get_pelanggan_by_id(pelanggan_id):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM pelanggan WHERE id = %s", (pelanggan_id,))
            return cur.fetchone()
    finally:
        conn.close()


def create_pelanggan(nama, email, telepon, alamat):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO pelanggan (nama, email, telepon, alamat)
                VALUES (%s, %s, %s, %s)
            """, (nama, email, telepon, alamat))
        conn.commit()
    finally:
        conn.close()


def update_pelanggan(pelanggan_id, nama, email, telepon, alamat):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE pelanggan
                SET nama=%s, email=%s, telepon=%s, alamat=%s
                WHERE id=%s
            """, (nama, email, telepon, alamat, pelanggan_id))
        conn.commit()
    finally:
        conn.close()


def delete_pelanggan(pelanggan_id):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM pelanggan WHERE id = %s", (pelanggan_id,))
        conn.commit()
    finally:
        conn.close()


# =============================================================================
# QUERY HELPERS — PESANAN
# =============================================================================
def get_all_pesanan(status=None, tgl_mulai=None, tgl_akhir=None, search=None):
    """List pesanan dengan filter status, range tanggal, dan search nama pelanggan."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            sql = """
                SELECT ps.*, pl.nama AS pelanggan_nama
                FROM pesanan ps
                JOIN pelanggan pl ON ps.pelanggan_id = pl.id
                WHERE 1=1
            """
            params = []
            if status:
                sql += " AND ps.status = %s"
                params.append(status)
            if tgl_mulai:
                sql += " AND DATE(ps.tanggal) >= %s"
                params.append(tgl_mulai)
            if tgl_akhir:
                sql += " AND DATE(ps.tanggal) <= %s"
                params.append(tgl_akhir)
            if search:
                sql += " AND pl.nama LIKE %s"
                params.append(f"%{search}%")
            sql += " ORDER BY ps.id DESC"
            cur.execute(sql, params)
            return cur.fetchall()
    finally:
        conn.close()


def get_pesanan_by_id(pesanan_id):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT ps.*, pl.nama AS pelanggan_nama, pl.email AS pelanggan_email,
                       pl.telepon AS pelanggan_telepon, pl.alamat AS pelanggan_alamat
                FROM pesanan ps
                JOIN pelanggan pl ON ps.pelanggan_id = pl.id
                WHERE ps.id = %s
            """, (pesanan_id,))
            return cur.fetchone()
    finally:
        conn.close()


def get_detail_pesanan(pesanan_id):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT dp.*, p.nama AS produk_nama
                FROM detail_pesanan dp
                JOIN produk p ON dp.produk_id = p.id
                WHERE dp.pesanan_id = %s
            """, (pesanan_id,))
            return cur.fetchall()
    finally:
        conn.close()


def create_pesanan(pelanggan_id, items, catatan=''):
    """
    Buat pesanan baru. items = list of dict: {produk_id, qty}.
    Otomatis:
    - Validasi stok cukup
    - Kurangi stok produk
    - Hitung subtotal dan total
    - Buat record pesanan + detail_pesanan dalam 1 transaksi
    Return (pesanan_id, None) bila sukses, (None, error_message) bila gagal.
    """
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            # Validasi stok dulu (lock baris dengan FOR UPDATE)
            total = 0
            validated = []
            for item in items:
                cur.execute(
                    "SELECT id, nama, harga, stok FROM produk WHERE id = %s FOR UPDATE",
                    (item['produk_id'],)
                )
                produk = cur.fetchone()
                if not produk:
                    conn.rollback()
                    return None, f"Produk ID {item['produk_id']} tidak ditemukan"
                if produk['stok'] < item['qty']:
                    conn.rollback()
                    return None, f"Stok '{produk['nama']}' tidak cukup (tersedia {produk['stok']})"
                subtotal = float(produk['harga']) * item['qty']
                total += subtotal
                validated.append({
                    'produk_id': produk['id'],
                    'qty':       item['qty'],
                    'harga':     float(produk['harga']),
                    'subtotal':  subtotal,
                })

            # Insert pesanan
            cur.execute(
                "INSERT INTO pesanan (pelanggan_id, total, catatan) VALUES (%s, %s, %s)",
                (pelanggan_id, total, catatan)
            )
            pesanan_id = cur.lastrowid

            # Insert detail + kurangi stok
            for v in validated:
                cur.execute("""
                    INSERT INTO detail_pesanan
                    (pesanan_id, produk_id, qty, harga_satuan, subtotal)
                    VALUES (%s, %s, %s, %s, %s)
                """, (pesanan_id, v['produk_id'], v['qty'], v['harga'], v['subtotal']))
                cur.execute(
                    "UPDATE produk SET stok = stok - %s WHERE id = %s",
                    (v['qty'], v['produk_id'])
                )

        conn.commit()
        return pesanan_id, None
    except Exception as e:
        conn.rollback()
        return None, str(e)
    finally:
        conn.close()


def update_status_pesanan(pesanan_id, status_baru):
    """
    Update status pesanan. Jika status = 'dibatalkan', kembalikan stok produk.
    """
    valid_status = ['pending', 'diproses', 'dikirim', 'selesai', 'dibatalkan']
    if status_baru not in valid_status:
        return False, "Status tidak valid"

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT status FROM pesanan WHERE id = %s", (pesanan_id,))
            row = cur.fetchone()
            if not row:
                return False, "Pesanan tidak ditemukan"

            status_lama = row['status']

            # Jika dibatalkan (dan sebelumnya belum dibatalkan), kembalikan stok
            if status_baru == 'dibatalkan' and status_lama != 'dibatalkan':
                cur.execute(
                    "SELECT produk_id, qty FROM detail_pesanan WHERE pesanan_id = %s",
                    (pesanan_id,)
                )
                for d in cur.fetchall():
                    cur.execute(
                        "UPDATE produk SET stok = stok + %s WHERE id = %s",
                        (d['qty'], d['produk_id'])
                    )

            cur.execute(
                "UPDATE pesanan SET status = %s WHERE id = %s",
                (status_baru, pesanan_id)
            )
        conn.commit()
        return True, None
    except Exception as e:
        conn.rollback()
        return False, str(e)
    finally:
        conn.close()


# =============================================================================
# QUERY HELPERS — DASHBOARD & LAPORAN
# =============================================================================
def get_dashboard_stats():
    """Ringkasan untuk halaman dashboard."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            stats = {}

            cur.execute("SELECT COUNT(*) AS c FROM produk")
            stats['total_produk'] = cur.fetchone()['c']

            cur.execute("SELECT COUNT(*) AS c FROM pelanggan")
            stats['total_pelanggan'] = cur.fetchone()['c']

            cur.execute("SELECT COUNT(*) AS c FROM pesanan")
            stats['total_pesanan'] = cur.fetchone()['c']

            cur.execute("SELECT COUNT(*) AS c FROM pesanan WHERE status = 'pending'")
            stats['pesanan_pending'] = cur.fetchone()['c']

            cur.execute("""
                SELECT COALESCE(SUM(total), 0) AS s FROM pesanan
                WHERE status != 'dibatalkan' AND DATE(tanggal) = CURDATE()
            """)
            stats['pendapatan_hari_ini'] = float(cur.fetchone()['s'])

            cur.execute("""
                SELECT COALESCE(SUM(total), 0) AS s FROM pesanan
                WHERE status = 'selesai'
            """)
            stats['total_pendapatan'] = float(cur.fetchone()['s'])

            # Produk stok menipis (<= 10)
            cur.execute("SELECT COUNT(*) AS c FROM produk WHERE stok <= 10")
            stats['stok_menipis'] = cur.fetchone()['c']

            return stats
    finally:
        conn.close()


def get_sales_last_7_days():
    """Data penjualan 7 hari terakhir untuk chart."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT
                    DATE(tanggal) AS tgl,
                    COALESCE(SUM(total), 0) AS total
                FROM pesanan
                WHERE status != 'dibatalkan'
                  AND tanggal >= DATE_SUB(CURDATE(), INTERVAL 6 DAY)
                GROUP BY DATE(tanggal)
                ORDER BY tgl ASC
            """)
            rows = cur.fetchall()
            data_map = {r['tgl'].strftime('%Y-%m-%d'): float(r['total']) for r in rows}

            # Pastikan semua 7 hari ada (isi 0 jika tidak ada data)
            from datetime import date, timedelta
            result = []
            for i in range(6, -1, -1):
                d = date.today() - timedelta(days=i)
                key = d.strftime('%Y-%m-%d')
                result.append({
                    'tgl': d.strftime('%d/%m'),
                    'total': data_map.get(key, 0),
                })
            return result
    finally:
        conn.close()


def get_top_produk_dashboard(limit=5):
    """Top produk terlaris untuk widget dashboard."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT p.nama, p.gambar_url,
                       SUM(dp.qty) AS total_terjual,
                       SUM(dp.subtotal) AS total_pendapatan
                FROM detail_pesanan dp
                JOIN produk p ON dp.produk_id = p.id
                JOIN pesanan ps ON dp.pesanan_id = ps.id
                WHERE ps.status != 'dibatalkan'
                GROUP BY p.id, p.nama, p.gambar_url
                ORDER BY total_terjual DESC
                LIMIT %s
            """, (limit,))
            return cur.fetchall()
    finally:
        conn.close()


def get_laporan_penjualan(tgl_mulai=None, tgl_akhir=None):
    """
    Laporan penjualan: ringkasan + daftar pesanan + produk terlaris.
    Hanya menghitung pesanan yang TIDAK dibatalkan.
    """
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            where_clause = "WHERE ps.status != 'dibatalkan'"
            params = []
            if tgl_mulai:
                where_clause += " AND DATE(ps.tanggal) >= %s"
                params.append(tgl_mulai)
            if tgl_akhir:
                where_clause += " AND DATE(ps.tanggal) <= %s"
                params.append(tgl_akhir)

            # Ringkasan
            cur.execute(f"""
                SELECT
                    COUNT(*)              AS jumlah_pesanan,
                    COALESCE(SUM(total),0) AS total_pendapatan,
                    COALESCE(AVG(total),0) AS rata_rata
                FROM pesanan ps
                {where_clause}
            """, params)
            ringkasan = cur.fetchone()

            # Daftar pesanan
            cur.execute(f"""
                SELECT ps.id, ps.tanggal, ps.status, ps.total, pl.nama AS pelanggan_nama
                FROM pesanan ps
                JOIN pelanggan pl ON ps.pelanggan_id = pl.id
                {where_clause}
                ORDER BY ps.tanggal DESC
            """, params)
            daftar = cur.fetchall()

            # Produk terlaris
            cur.execute(f"""
                SELECT p.nama,
                       SUM(dp.qty)      AS total_terjual,
                       SUM(dp.subtotal) AS total_pendapatan
                FROM detail_pesanan dp
                JOIN produk p   ON dp.produk_id  = p.id
                JOIN pesanan ps ON dp.pesanan_id = ps.id
                {where_clause}
                GROUP BY p.id, p.nama
                ORDER BY total_terjual DESC
                LIMIT 10
            """, params)
            terlaris = cur.fetchall()

            return {
                'ringkasan': ringkasan,
                'daftar':    daftar,
                'terlaris':  terlaris,
            }
    finally:
        conn.close()