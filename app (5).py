"""
StayEase – Hotel Booking and Occupancy Analytics
================================================
Single-file college project: app.py

Install:
    pip install streamlit mysql-connector-python pymongo pandas plotly

Run:
    streamlit run app.py

Requirements:
    - MySQL Server running
    - MongoDB running locally OR a MongoDB Atlas connection string
    - MongoDB Compass is optional (use it to inspect the reviews collection)

Default connections:
    MySQL:   localhost, user=root, password blank, database=stayease
    MongoDB: mongodb://localhost:27017/

You can change connection settings in the sidebar. Do not commit real passwords
or connection strings to a public GitHub repository.
"""

import os
from datetime import date, timedelta
from decimal import Decimal

import pandas as pd
import plotly.express as px
import streamlit as st
import mysql.connector
from mysql.connector import Error
from pymongo import MongoClient, TEXT
from pymongo.errors import PyMongoError


# ----------------------------- PAGE CONFIG -----------------------------

st.set_page_config(
    page_title="StayEase | Hotel Analytics",
    page_icon="🏨",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
    .main {background-color: #f7f9fc;}
    .block-container {padding-top: 1.5rem; padding-bottom: 2rem;}
    div[data-testid="stMetric"] {
        background: white; border: 1px solid #e8edf5;
        padding: 15px; border-radius: 12px;
    }
    .hero {
        padding: 22px 25px; border-radius: 15px; color: white;
        background: linear-gradient(110deg,#07549a,#1484c7);
        margin-bottom: 18px;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

st.markdown(
    """
    <div class="hero">
      <h1 style="margin:0">🏨 StayEase Hospitality</h1>
      <p style="margin:6px 0 0 0;font-size:18px">
        Hotel Booking and Occupancy Analytics
      </p>
    </div>
    """,
    unsafe_allow_html=True,
)


# ----------------------------- CONNECTIONS -----------------------------

def get_mysql_connection(host, port, user, password, database):
    """Create the database if it does not exist, then return a DB connection."""
    root_conn = mysql.connector.connect(
        host=host, port=int(port), user=user, password=password
    )
    root_cursor = root_conn.cursor()
    root_cursor.execute(
        f"CREATE DATABASE IF NOT EXISTS `{database}` "
        "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
    )
    root_cursor.close()
    root_conn.close()

    return mysql.connector.connect(
        host=host,
        port=int(port),
        user=user,
        password=password,
        database=database,
        autocommit=False,
    )


def setup_mysql(conn):
    """Create normalized relational tables and overlap-prevention triggers."""
    cur = conn.cursor()

    statements = [
        """
        CREATE TABLE IF NOT EXISTS hotels (
            hotel_id INT AUTO_INCREMENT PRIMARY KEY,
            hotel_name VARCHAR(120) NOT NULL,
            city VARCHAR(80) NOT NULL,
            address VARCHAR(255),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS room_types (
            room_type_id INT AUTO_INCREMENT PRIMARY KEY,
            hotel_id INT NOT NULL,
            type_name VARCHAR(60) NOT NULL,
            description VARCHAR(255),
            base_price DECIMAL(10,2) NOT NULL,
            capacity INT NOT NULL DEFAULT 2,
            UNIQUE KEY uq_hotel_room_type (hotel_id, type_name),
            FOREIGN KEY (hotel_id) REFERENCES hotels(hotel_id)
                ON DELETE CASCADE
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS rooms (
            room_id INT AUTO_INCREMENT PRIMARY KEY,
            hotel_id INT NOT NULL,
            room_type_id INT NOT NULL,
            room_number VARCHAR(20) NOT NULL,
            floor_number INT DEFAULT 1,
            room_status ENUM('Available','Maintenance') DEFAULT 'Available',
            UNIQUE KEY uq_hotel_room (hotel_id, room_number),
            FOREIGN KEY (hotel_id) REFERENCES hotels(hotel_id),
            FOREIGN KEY (room_type_id) REFERENCES room_types(room_type_id)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS guests (
            guest_id INT AUTO_INCREMENT PRIMARY KEY,
            full_name VARCHAR(120) NOT NULL,
            email VARCHAR(150) UNIQUE,
            phone VARCHAR(30),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS bookings (
            booking_id INT AUTO_INCREMENT PRIMARY KEY,
            room_id INT NOT NULL,
            guest_id INT NOT NULL,
            check_in DATE NOT NULL,
            check_out DATE NOT NULL,
            booking_status ENUM('Booked','Checked-in','Checked-out','Cancelled')
                DEFAULT 'Booked',
            booking_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            total_amount DECIMAL(10,2) NOT NULL DEFAULT 0,
            FOREIGN KEY (room_id) REFERENCES rooms(room_id),
            FOREIGN KEY (guest_id) REFERENCES guests(guest_id),
            CHECK (check_out > check_in)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS payments (
            payment_id INT AUTO_INCREMENT PRIMARY KEY,
            booking_id INT NOT NULL,
            amount DECIMAL(10,2) NOT NULL,
            payment_method ENUM('Cash','Card','UPI','Online') DEFAULT 'UPI',
            payment_status ENUM('Pending','Paid','Refunded') DEFAULT 'Paid',
            payment_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (booking_id) REFERENCES bookings(booking_id)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS services (
            service_id INT AUTO_INCREMENT PRIMARY KEY,
            hotel_id INT NOT NULL,
            service_name VARCHAR(100) NOT NULL,
            service_price DECIMAL(10,2) NOT NULL DEFAULT 0,
            FOREIGN KEY (hotel_id) REFERENCES hotels(hotel_id)
        )
        """,
    ]

    for sql in statements:
        cur.execute(sql)

    # MySQL triggers prevent date-overlapping active bookings for the same room.
    cur.execute("DROP TRIGGER IF EXISTS prevent_booking_overlap_insert")
    cur.execute(
        """
        CREATE TRIGGER prevent_booking_overlap_insert
        BEFORE INSERT ON bookings
        FOR EACH ROW
        BEGIN
            IF NEW.booking_status <> 'Cancelled'
               AND EXISTS (
                   SELECT 1 FROM bookings b
                   WHERE b.room_id = NEW.room_id
                     AND b.booking_status <> 'Cancelled'
                     AND NEW.check_in < b.check_out
                     AND NEW.check_out > b.check_in
               )
            THEN
                SIGNAL SQLSTATE '45000'
                SET MESSAGE_TEXT = 'Room already has an overlapping booking';
            END IF;
        END
        """
    )

    cur.execute("DROP TRIGGER IF EXISTS prevent_booking_overlap_update")
    cur.execute(
        """
        CREATE TRIGGER prevent_booking_overlap_update
        BEFORE UPDATE ON bookings
        FOR EACH ROW
        BEGIN
            IF NEW.booking_status <> 'Cancelled'
               AND EXISTS (
                   SELECT 1 FROM bookings b
                   WHERE b.room_id = NEW.room_id
                     AND b.booking_id <> NEW.booking_id
                     AND b.booking_status <> 'Cancelled'
                     AND NEW.check_in < b.check_out
                     AND NEW.check_out > b.check_in
               )
            THEN
                SIGNAL SQLSTATE '45000'
                SET MESSAGE_TEXT = 'Room already has an overlapping booking';
            END IF;
        END
        """
    )

    conn.commit()
    cur.close()


def get_mongo_database(uri, database_name):
    client = MongoClient(uri, serverSelectionTimeoutMS=4000)
    client.admin.command("ping")
    db = client[database_name]
    db.guest_reviews.create_index([("comment", TEXT)])
    db.guest_reviews.create_index("demo_seed_key", unique=True, sparse=True)
    return client, db


def query_df(conn, sql, params=None):
    return pd.read_sql(sql, conn, params=params)


# ----------------------------- SIDEBAR -----------------------------

with st.sidebar:
    st.header("⚙️ Database Settings")
    st.caption("Use your local MySQL and MongoDB details.")

    mysql_host = st.text_input("MySQL host", value=os.getenv("MYSQL_HOST", "localhost"))
    mysql_port = st.number_input("MySQL port", min_value=1, max_value=65535, value=3306)
    mysql_user = st.text_input("MySQL username", value=os.getenv("MYSQL_USER", "root"))
    mysql_password = st.text_input(
        "MySQL password", value=os.getenv("MYSQL_PASSWORD", ""), type="password"
    )
    mysql_db_name = st.text_input("MySQL database", value="stayease")

    st.divider()
    mongo_uri = st.text_input(
        "MongoDB URI",
        value=os.getenv("MONGODB_URI", "mongodb://localhost:27017/"),
        type="password",
    )
    mongo_db_name = st.text_input("MongoDB database", value="stayease_reviews")

    connect_clicked = st.button("Connect databases", type="primary", use_container_width=True)

if "db_ready" not in st.session_state:
    st.session_state.db_ready = False

if connect_clicked or st.session_state.db_ready:
    try:
        if connect_clicked or "mysql_conn" not in st.session_state:
            st.session_state.mysql_conn = get_mysql_connection(
                mysql_host, mysql_port, mysql_user, mysql_password, mysql_db_name
            )
            setup_mysql(st.session_state.mysql_conn)

        if connect_clicked or "mongo_db" not in st.session_state:
            client, db = get_mongo_database(mongo_uri, mongo_db_name)
            st.session_state.mongo_client = client
            st.session_state.mongo_db = db

        st.session_state.db_ready = True
    except Exception as exc:
        st.session_state.db_ready = False
        st.error(f"Database connection failed: {exc}")
        st.info(
            "Check that MySQL and MongoDB are running, and verify your username, "
            "password, host and port."
        )

if not st.session_state.db_ready:
    st.warning("Connect to MySQL and MongoDB from the sidebar to start using StayEase.")
    st.markdown(
        """
        **Before connecting:**
        1. Start MySQL Server.
        2. Start MongoDB Server (or prepare your Atlas URI).
        3. Enter your database credentials in the sidebar.
        4. Click **Connect databases**.

        The application automatically creates the `stayease` SQL database,
        its tables, and the MongoDB reviews collection/index.
        """
    )
    st.stop()

conn = st.session_state.mysql_conn
mongo_db = st.session_state.mongo_db


# ----------------------------- HELPERS -----------------------------

def run_sql(sql, params=None):
    cur = conn.cursor()
    cur.execute(sql, params or ())
    conn.commit()
    last_id = cur.lastrowid
    cur.close()
    return last_id


def load_hotels():
    return query_df(conn, "SELECT hotel_id, hotel_name, city FROM hotels ORDER BY hotel_name")


def load_rooms():
    return query_df(
        conn,
        """
        SELECT r.room_id, r.room_number, r.floor_number, r.room_status,
               h.hotel_name, rt.type_name, rt.base_price, rt.capacity
        FROM rooms r
        JOIN hotels h ON h.hotel_id = r.hotel_id
        JOIN room_types rt ON rt.room_type_id = r.room_type_id
        ORDER BY h.hotel_name, r.room_number
        """,
    )


def load_bookings():
    return query_df(
        conn,
        """
        SELECT b.booking_id, h.hotel_name, r.room_number, g.full_name,
               rt.type_name, b.check_in, b.check_out, b.booking_status,
               b.total_amount
        FROM bookings b
        JOIN rooms r ON r.room_id=b.room_id
        JOIN hotels h ON h.hotel_id=r.hotel_id
        JOIN room_types rt ON rt.room_type_id=r.room_type_id
        JOIN guests g ON g.guest_id=b.guest_id
        ORDER BY b.booking_id DESC
        """,
    )


def money(value):
    return f"₹{float(value or 0):,.2f}"


def load_demo_data():
    """Create the requested StayEase sample hotel, rooms, guests, bookings,
    payments and MongoDB reviews. Safe to run repeatedly for the same demo data.
    """
    cur = conn.cursor(dictionary=True)
    try:
        # 1) Hotel
        cur.execute(
            "SELECT hotel_id FROM hotels WHERE hotel_name=%s AND city=%s LIMIT 1",
            ("StayEase Grand Hotel", "Bengaluru"),
        )
        row = cur.fetchone()
        if row:
            hotel_id = row["hotel_id"]
        else:
            cur.execute(
                "INSERT INTO hotels (hotel_name, city, address) VALUES (%s,%s,%s)",
                ("StayEase Grand Hotel", "Bengaluru", "Bengaluru, Karnataka, India"),
            )
            hotel_id = cur.lastrowid

        # 2) Deluxe room type
        cur.execute(
            "SELECT room_type_id FROM room_types WHERE hotel_id=%s AND type_name=%s LIMIT 1",
            (hotel_id, "Deluxe"),
        )
        row = cur.fetchone()
        if row:
            room_type_id = row["room_type_id"]
            cur.execute(
                "UPDATE room_types SET base_price=%s, capacity=%s WHERE room_type_id=%s",
                (3000.00, 2, room_type_id),
            )
        else:
            cur.execute(
                """INSERT INTO room_types
                   (hotel_id,type_name,description,base_price,capacity)
                   VALUES (%s,%s,%s,%s,%s)""",
                (hotel_id, "Deluxe", "Comfortable deluxe room for two guests", 3000.00, 2),
            )
            room_type_id = cur.lastrowid

        # 3) Rooms 101–104
        room_ids = {}
        for room_number in ("101", "102", "103", "104"):
            cur.execute(
                "SELECT room_id FROM rooms WHERE hotel_id=%s AND room_number=%s LIMIT 1",
                (hotel_id, room_number),
            )
            row = cur.fetchone()
            if row:
                room_ids[room_number] = row["room_id"]
            else:
                cur.execute(
                    """INSERT INTO rooms
                       (hotel_id,room_type_id,room_number,floor_number,room_status)
                       VALUES (%s,%s,%s,%s,'Available')""",
                    (hotel_id, room_type_id, room_number, 1),
                )
                room_ids[room_number] = cur.lastrowid

        # 4) Three sample guests (unique demo emails make repeat runs safe)
        guest_specs = [
            ("Aarav Sharma", "aarav.demo@stayease.example", "+91-9000000101"),
            ("Diya Reddy", "diya.demo@stayease.example", "+91-9000000102"),
            ("Rohan Kumar", "rohan.demo@stayease.example", "+91-9000000103"),
        ]
        guest_ids = {}
        for name, email, phone in guest_specs:
            cur.execute("SELECT guest_id FROM guests WHERE email=%s LIMIT 1", (email,))
            row = cur.fetchone()
            if row:
                guest_ids[email] = row["guest_id"]
            else:
                cur.execute(
                    "INSERT INTO guests (full_name,email,phone) VALUES (%s,%s,%s)",
                    (name, email, phone),
                )
                guest_ids[email] = cur.lastrowid

        # 5) Sample bookings: past completed, future booked, current checked-in,
        # and a cancelled booking. Dates are relative to today for repeat demos.
        today = date.today()
        booking_specs = [
            ("101", "aarav.demo@stayease.example", today - timedelta(days=30),
             today - timedelta(days=28), "Checked-out", 6000.00),
            ("102", "diya.demo@stayease.example", today + timedelta(days=5),
             today + timedelta(days=8), "Booked", 9000.00),
            ("103", "rohan.demo@stayease.example", today - timedelta(days=1),
             today + timedelta(days=2), "Checked-in", 9000.00),
            ("104", "aarav.demo@stayease.example", today + timedelta(days=15),
             today + timedelta(days=17), "Cancelled", 6000.00),
        ]
        booking_ids = {}
        for room_number, email, check_in, check_out, status, total in booking_specs:
            guest_id = guest_ids[email]
            cur.execute(
                """SELECT booking_id FROM bookings
                   WHERE room_id=%s AND guest_id=%s AND check_in=%s AND check_out=%s
                   LIMIT 1""",
                (room_ids[room_number], guest_id, check_in, check_out),
            )
            row = cur.fetchone()
            if row:
                booking_id = row["booking_id"]
                cur.execute(
                    "UPDATE bookings SET booking_status=%s,total_amount=%s WHERE booking_id=%s",
                    (status, total, booking_id),
                )
            else:
                cur.execute(
                    """INSERT INTO bookings
                       (room_id,guest_id,check_in,check_out,booking_status,total_amount)
                       VALUES (%s,%s,%s,%s,%s,%s)""",
                    (room_ids[room_number], guest_id, check_in, check_out, status, total),
                )
                booking_id = cur.lastrowid
            booking_ids[room_number] = booking_id

        # 6) Payment rows: paid, pending and refunded examples
        payment_specs = [
            ("101", 6000.00, "UPI", "Paid"),
            ("102", 9000.00, "Card", "Pending"),
            ("103", 9000.00, "UPI", "Paid"),
            ("104", 6000.00, "Online", "Refunded"),
        ]
        for room_number, amount, method, status in payment_specs:
            booking_id = booking_ids[room_number]
            cur.execute(
                "SELECT payment_id FROM payments WHERE booking_id=%s LIMIT 1",
                (booking_id,),
            )
            row = cur.fetchone()
            if row:
                cur.execute(
                    """UPDATE payments SET amount=%s,payment_method=%s,
                       payment_status=%s WHERE payment_id=%s""",
                    (amount, method, status, row["payment_id"]),
                )
            else:
                cur.execute(
                    """INSERT INTO payments
                       (booking_id,amount,payment_method,payment_status)
                       VALUES (%s,%s,%s,%s)""",
                    (booking_id, amount, method, status),
                )

        conn.commit()

        # 7) MongoDB guest reviews (upsert avoids duplicate demo reviews)
        review_specs = [
            {
                "demo_seed_key": "stayease_demo_review_1",
                "guest_name": "Aarav Sharma", "hotel_id": hotel_id,
                "hotel_name": "StayEase Grand Hotel", "room_type_id": room_type_id,
                "room_type": "Deluxe", "rating": 5, "stay_length": 2,
                "season": "Autumn",
                "comment": "Excellent service, clean room and a comfortable stay.",
            },
            {
                "demo_seed_key": "stayease_demo_review_2",
                "guest_name": "Diya Reddy", "hotel_id": hotel_id,
                "hotel_name": "StayEase Grand Hotel", "room_type_id": room_type_id,
                "room_type": "Deluxe", "rating": 4, "stay_length": 3,
                "season": "Winter",
                "comment": "Very good room and friendly staff. Check-in was smooth.",
            },
            {
                "demo_seed_key": "stayease_demo_review_3",
                "guest_name": "Rohan Kumar", "hotel_id": hotel_id,
                "hotel_name": "StayEase Grand Hotel", "room_type_id": room_type_id,
                "room_type": "Deluxe", "rating": 5, "stay_length": 3,
                "season": "Autumn",
                "comment": "Great value, peaceful atmosphere and helpful staff.",
            },
        ]
        for review in review_specs:
            mongo_db.guest_reviews.update_one(
                {"demo_seed_key": review["demo_seed_key"]},
                {"$set": review},
                upsert=True,
            )

        return (
            "Demo data loaded: 1 hotel, 1 Deluxe room type, 4 rooms, "
            "3 guests, 4 bookings, 4 payments and 3 MongoDB reviews."
        )
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()


# ----------------------------- NAVIGATION -----------------------------

page = st.sidebar.radio(
    "Navigation",
    [
        "Dashboard",
        "Hotels & Room Types",
        "Rooms",
        "Guests",
        "Bookings",
        "Payments",
        "Guest Reviews (MongoDB)",
        "Analytics",
    ],
)


# ----------------------------- DASHBOARD -----------------------------

if page == "Dashboard":
    st.subheader("📊 Hotel Performance Overview")
    with st.expander("🚀 Load complete sample project data", expanded=True):
        st.write(
            "Create the StayEase Grand Hotel demo setup: Deluxe rooms 101–104, "
            "three guests, sample bookings and payments, plus MongoDB reviews."
        )
        if st.button("Load Demo Data", type="primary", key="load_demo_data"):
            try:
                message = load_demo_data()
                st.success(message)
                st.rerun()
            except Exception as exc:
                st.error(f"Could not load demo data: {exc}")

    try:
        totals = query_df(
            conn,
            """
            SELECT
              (SELECT COUNT(*) FROM hotels) AS hotels,
              (SELECT COUNT(*) FROM rooms) AS rooms,
              (SELECT COUNT(*) FROM guests) AS guests,
              (SELECT COUNT(*) FROM bookings) AS bookings,
              (SELECT COALESCE(SUM(amount),0) FROM payments
                WHERE payment_status='Paid') AS revenue
            """,
        ).iloc[0]

        today = date.today()
        occupied = query_df(
            conn,
            """
            SELECT COUNT(DISTINCT room_id) AS occupied
            FROM bookings
            WHERE booking_status IN ('Booked','Checked-in')
              AND check_in <= %s AND check_out > %s
            """,
            (today, today),
        ).iloc[0]["occupied"]

        total_rooms = int(totals["rooms"])
        occupancy = (int(occupied) / total_rooms * 100) if total_rooms else 0

        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric("Hotels", int(totals["hotels"]))
        c2.metric("Rooms", total_rooms)
        c3.metric("Guests", int(totals["guests"]))
        c4.metric("Bookings", int(totals["bookings"]))
        c5.metric("Paid revenue", money(totals["revenue"]))

        st.metric("Current occupancy", f"{occupancy:.1f}%")
        left, right = st.columns(2)

        with left:
            status_df = query_df(
                conn,
                "SELECT booking_status, COUNT(*) AS total FROM bookings GROUP BY booking_status",
            )
            if not status_df.empty:
                fig = px.pie(status_df, names="booking_status", values="total",
                             title="Bookings by status", hole=0.45)
                st.plotly_chart(fig, use_container_width=True)
            else:
                st.info("Add bookings to see booking status analytics.")

        with right:
            rev_df = query_df(
                conn,
                """
                SELECT rt.type_name, COALESCE(SUM(p.amount),0) AS revenue
                FROM room_types rt
                LEFT JOIN rooms r ON r.room_type_id=rt.room_type_id
                LEFT JOIN bookings b ON b.room_id=r.room_id
                LEFT JOIN payments p ON p.booking_id=b.booking_id
                    AND p.payment_status='Paid'
                GROUP BY rt.room_type_id, rt.type_name
                """,
            )
            if not rev_df.empty:
                fig = px.bar(rev_df, x="type_name", y="revenue",
                             title="Paid revenue by room type",
                             labels={"type_name": "Room type", "revenue": "Revenue (₹)"})
                st.plotly_chart(fig, use_container_width=True)
            else:
                st.info("Add room types and payments to see revenue.")

        st.markdown("#### Latest bookings")
        recent = load_bookings()
        st.dataframe(recent.head(10), use_container_width=True, hide_index=True)
    except Exception as exc:
        st.error(f"Could not load dashboard: {exc}")


# ----------------------------- HOTELS AND ROOM TYPES -----------------------------

elif page == "Hotels & Room Types":
    st.subheader("🏨 Hotel and Room Type Management")
    tab1, tab2 = st.tabs(["Add hotel", "Add room type"])

    with tab1:
        with st.form("hotel_form", clear_on_submit=True):
            hotel_name = st.text_input("Hotel name")
            city = st.text_input("City")
            address = st.text_area("Address")
            submitted = st.form_submit_button("Save hotel")
            if submitted:
                if hotel_name.strip() and city.strip():
                    try:
                        run_sql(
                            "INSERT INTO hotels (hotel_name, city, address) VALUES (%s,%s,%s)",
                            (hotel_name.strip(), city.strip(), address.strip()),
                        )
                        st.success("Hotel added successfully.")
                    except Error as exc:
                        st.error(str(exc))
                else:
                    st.warning("Hotel name and city are required.")

    with tab2:
        hotels = load_hotels()
        if hotels.empty:
            st.info("Add a hotel first.")
        else:
            hotel_map = {
                f"{r.hotel_name} — {r.city} (ID {r.hotel_id})": int(r.hotel_id)
                for r in hotels.itertuples()
            }
            with st.form("room_type_form", clear_on_submit=True):
                selected_hotel = st.selectbox("Hotel", list(hotel_map))
                type_name = st.selectbox(
                    "Room type", ["Standard", "Deluxe", "Suite", "Family", "Executive"]
                )
                description = st.text_input("Description")
                base_price = st.number_input("Price per night (₹)", min_value=0.0, value=1500.0)
                capacity = st.number_input("Guest capacity", min_value=1, max_value=20, value=2)
                submitted = st.form_submit_button("Save room type")
                if submitted:
                    try:
                        run_sql(
                            """
                            INSERT INTO room_types
                            (hotel_id,type_name,description,base_price,capacity)
                            VALUES (%s,%s,%s,%s,%s)
                            """,
                            (hotel_map[selected_hotel], type_name, description,
                             base_price, capacity),
                        )
                        st.success("Room type added.")
                    except Error as exc:
                        st.error(f"Could not add room type: {exc}")

    st.markdown("#### Hotels")
    st.dataframe(load_hotels(), use_container_width=True, hide_index=True)
    st.markdown("#### Room types")
    st.dataframe(
        query_df(
            conn,
            """
            SELECT rt.room_type_id,h.hotel_name,rt.type_name,rt.description,
                   rt.base_price,rt.capacity
            FROM room_types rt JOIN hotels h ON h.hotel_id=rt.hotel_id
            ORDER BY h.hotel_name,rt.type_name
            """,
        ),
        use_container_width=True,
        hide_index=True,
    )


# ----------------------------- ROOMS -----------------------------

elif page == "Rooms":
    st.subheader("🛏️ Room Management")
    hotels = load_hotels()
    types = query_df(
        conn,
        """
        SELECT rt.room_type_id,rt.type_name,h.hotel_id,h.hotel_name
        FROM room_types rt JOIN hotels h ON h.hotel_id=rt.hotel_id
        ORDER BY h.hotel_name,rt.type_name
        """,
    )

    if hotels.empty or types.empty:
        st.info("Create a hotel and at least one room type first.")
    else:
        type_map = {
            f"{r.hotel_name} — {r.type_name} (type ID {r.room_type_id})":
                (int(r.room_type_id), int(r.hotel_id))
            for r in types.itertuples()
        }
        with st.form("room_form", clear_on_submit=True):
            chosen_type = st.selectbox("Hotel and room type", list(type_map))
            room_number = st.text_input("Room number (e.g. 101)")
            floor = st.number_input("Floor", min_value=0, max_value=100, value=1)
            submitted = st.form_submit_button("Add room")
            if submitted:
                type_id, hotel_id = type_map[chosen_type]
                if room_number.strip():
                    try:
                        run_sql(
                            """
                            INSERT INTO rooms
                            (hotel_id,room_type_id,room_number,floor_number)
                            VALUES (%s,%s,%s,%s)
                            """,
                            (hotel_id, type_id, room_number.strip(), floor),
                        )
                        st.success("Room added.")
                    except Error as exc:
                        st.error(f"Could not add room: {exc}")
                else:
                    st.warning("Enter a room number.")

    st.dataframe(load_rooms(), use_container_width=True, hide_index=True)


# ----------------------------- GUESTS -----------------------------

elif page == "Guests":
    st.subheader("👤 Guest Management")
    with st.form("guest_form", clear_on_submit=True):
        full_name = st.text_input("Guest full name")
        email = st.text_input("Email")
        phone = st.text_input("Phone")
        submitted = st.form_submit_button("Add guest")
        if submitted:
            if full_name.strip():
                try:
                    run_sql(
                        "INSERT INTO guests (full_name,email,phone) VALUES (%s,%s,%s)",
                        (full_name.strip(), email.strip() or None, phone.strip()),
                    )
                    st.success("Guest added.")
                except Error as exc:
                    st.error(f"Could not add guest: {exc}")
            else:
                st.warning("Guest name is required.")

    guests_df = query_df(
        conn, "SELECT guest_id,full_name,email,phone,created_at FROM guests ORDER BY guest_id DESC"
    )
    st.dataframe(guests_df, use_container_width=True, hide_index=True)


# ----------------------------- BOOKINGS -----------------------------

elif page == "Bookings":
    st.subheader("📅 Booking Management")
    rooms = load_rooms()
    guests = query_df(conn, "SELECT guest_id,full_name,email FROM guests ORDER BY full_name")

    if rooms.empty:
        st.info("Add rooms before creating bookings.")
    elif guests.empty:
        st.info("Add guests before creating bookings.")
    else:
        room_map = {
            f"{r.hotel_name} | Room {r.room_number} | {r.type_name} — ₹{r.base_price}/night":
                (int(r.room_id), float(r.base_price), r.room_status)
            for r in rooms.itertuples()
        }
        guest_map = {
            f"{r.full_name} (ID {r.guest_id})": int(r.guest_id)
            for r in guests.itertuples()
        }

        with st.form("booking_form", clear_on_submit=True):
            chosen_room = st.selectbox("Room", list(room_map))
            chosen_guest = st.selectbox("Guest", list(guest_map))
            check_in = st.date_input("Check-in date", value=date.today() + timedelta(days=1))
            check_out = st.date_input("Check-out date", value=date.today() + timedelta(days=2))
            submitted = st.form_submit_button("Create booking")
            if submitted:
                room_id, nightly_price, room_status = room_map[chosen_room]
                if check_out <= check_in:
                    st.error("Check-out must be after check-in.")
                elif room_status != "Available":
                    st.error("This room is marked for maintenance.")
                else:
                    nights = (check_out - check_in).days
                    total = Decimal(str(nightly_price)) * nights
                    try:
                        booking_id = run_sql(
                            """
                            INSERT INTO bookings
                            (room_id,guest_id,check_in,check_out,total_amount)
                            VALUES (%s,%s,%s,%s,%s)
                            """,
                            (room_id, guest_map[chosen_guest], check_in, check_out, total),
                        )
                        st.success(f"Booking #{booking_id} created. Total: {money(total)}")
                    except Error as exc:
                        st.error(
                            "Booking was not created. The room may already be booked "
                            f"for those dates. Database message: {exc}"
                        )

    st.markdown("#### Update booking status")
    booking_df = load_bookings()
    if not booking_df.empty:
        booking_ids = booking_df["booking_id"].astype(int).tolist()
        with st.form("booking_status_form"):
            selected_booking = st.selectbox("Booking ID", booking_ids)
            new_status = st.selectbox(
                "New status", ["Booked", "Checked-in", "Checked-out", "Cancelled"]
            )
            submitted = st.form_submit_button("Update status")
            if submitted:
                try:
                    run_sql(
                        "UPDATE bookings SET booking_status=%s WHERE booking_id=%s",
                        (new_status, selected_booking),
                    )
                    st.success("Booking status updated.")
                except Error as exc:
                    st.error(f"Could not update booking: {exc}")

    st.markdown("#### All bookings")
    st.dataframe(load_bookings(), use_container_width=True, hide_index=True)


# ----------------------------- PAYMENTS -----------------------------

elif page == "Payments":
    st.subheader("💳 Payment Management")
    bookings = query_df(
        conn,
        """
        SELECT b.booking_id,g.full_name,h.hotel_name,b.total_amount
        FROM bookings b
        JOIN guests g ON g.guest_id=b.guest_id
        JOIN rooms r ON r.room_id=b.room_id
        JOIN hotels h ON h.hotel_id=r.hotel_id
        ORDER BY b.booking_id DESC
        """,
    )
    if bookings.empty:
        st.info("Create a booking before recording a payment.")
    else:
        booking_map = {
            f"Booking #{r.booking_id} — {r.full_name} — {r.hotel_name}":
                (int(r.booking_id), float(r.total_amount))
            for r in bookings.itertuples()
        }
        with st.form("payment_form", clear_on_submit=True):
            selected = st.selectbox("Booking", list(booking_map))
            amount_default = booking_map[selected][1]
            amount = st.number_input("Amount (₹)", min_value=0.0, value=amount_default)
            method = st.selectbox("Payment method", ["UPI", "Card", "Cash", "Online"])
            status = st.selectbox("Payment status", ["Paid", "Pending", "Refunded"])
            submitted = st.form_submit_button("Save payment")
            if submitted:
                booking_id = booking_map[selected][0]
                try:
                    run_sql(
                        """
                        INSERT INTO payments
                        (booking_id,amount,payment_method,payment_status)
                        VALUES (%s,%s,%s,%s)
                        """,
                        (booking_id, amount, method, status),
                    )
                    st.success("Payment record saved.")
                except Error as exc:
                    st.error(str(exc))

    payments_df = query_df(
        conn,
        """
        SELECT p.payment_id,p.booking_id,g.full_name,p.amount,
               p.payment_method,p.payment_status,p.payment_date
        FROM payments p
        JOIN bookings b ON b.booking_id=p.booking_id
        JOIN guests g ON g.guest_id=b.guest_id
        ORDER BY p.payment_id DESC
        """,
    )
    st.dataframe(payments_df, use_container_width=True, hide_index=True)


# ----------------------------- MONGODB REVIEWS -----------------------------

elif page == "Guest Reviews (MongoDB)":
    st.subheader("⭐ Guest Reviews — MongoDB")
    hotels = load_hotels()
    if hotels.empty:
        st.info("Add a hotel in the Hotels & Room Types page before adding reviews.")
    else:
        hotel_options = {
            f"{r.hotel_name} — {r.city} (ID {r.hotel_id})": int(r.hotel_id)
            for r in hotels.itertuples()
        }
        room_type_df = query_df(
            conn,
            "SELECT room_type_id,type_name FROM room_types ORDER BY type_name",
        )
        room_type_options = {"Not specified": None}
        for r in room_type_df.itertuples():
            room_type_options[f"{r.type_name} (ID {r.room_type_id})"] = int(r.room_type_id)

        with st.expander("➕ Add a guest review", expanded=True):
            with st.form("review_form", clear_on_submit=True):
                reviewer = st.text_input("Guest name")
                review_hotel = st.selectbox("Hotel", list(hotel_options))
                review_room_type = st.selectbox("Room type", list(room_type_options))
                rating = st.slider("Rating", min_value=1, max_value=5, value=5)
                stay_length = st.number_input("Length of stay (nights)", min_value=1, max_value=365, value=2)
                season = st.selectbox("Season", ["Winter", "Spring", "Summer", "Autumn"])
                comment = st.text_area("Review comment")
                submitted = st.form_submit_button("Save review")
                if submitted:
                    if reviewer.strip() and comment.strip():
                        doc = {
                            "guest_name": reviewer.strip(),
                            "hotel_id": hotel_options[review_hotel],
                            "hotel_name": review_hotel.split(" — ")[0],
                            "room_type_id": room_type_options[review_room_type],
                            "room_type": review_room_type.split(" (ID")[0],
                            "rating": int(rating),
                            "stay_length": int(stay_length),
                            "season": season,
                            "comment": comment.strip(),
                        }
                        try:
                            mongo_db.guest_reviews.insert_one(doc)
                            st.success("Review saved in MongoDB.")
                        except PyMongoError as exc:
                            st.error(f"MongoDB error: {exc}")
                    else:
                        st.warning("Guest name and comment are required.")

    st.markdown("#### Search reviews")
    search_text = st.text_input("Search review comments")
    try:
        if search_text.strip():
            review_docs = list(
                mongo_db.guest_reviews.find(
                    {"$text": {"$search": search_text.strip()}}
                ).sort("_id", -1).limit(100)
            )
        else:
            review_docs = list(
                mongo_db.guest_reviews.find().sort("_id", -1).limit(100)
            )

        for doc in review_docs:
            with st.container(border=True):
                col1, col2 = st.columns([4, 1])
                with col1:
                    st.write(f"**{doc.get('guest_name', 'Guest')}** — {doc.get('hotel_name', 'Hotel')}")
                    st.write("⭐" * int(doc.get("rating", 0)))
                    st.write(doc.get("comment", ""))
                    st.caption(
                        f"Room: {doc.get('room_type', 'Not specified')} | "
                        f"Stay: {doc.get('stay_length', '-')} nights | "
                        f"Season: {doc.get('season', '-')}"
                    )
                with col2:
                    st.caption(f"Mongo ID: {str(doc['_id'])[-8:]}")
                    if st.button("Delete", key=f"delete_{doc['_id']}"):
                        mongo_db.guest_reviews.delete_one({"_id": doc["_id"]})
                        st.rerun()
    except PyMongoError as exc:
        st.error(f"Could not load reviews: {exc}")

    st.markdown("#### Review aggregation by hotel")
    try:
        pipeline = [
            {
                "$group": {
                    "_id": "$hotel_name",
                    "average_rating": {"$avg": "$rating"},
                    "review_count": {"$sum": 1},
                    "average_stay": {"$avg": "$stay_length"},
                }
            },
            {"$sort": {"average_rating": -1}},
        ]
        agg = list(mongo_db.guest_reviews.aggregate(pipeline))
        if agg:
            agg_df = pd.DataFrame(
                [
                    {
                        "Hotel": x["_id"],
                        "Average rating": round(x["average_rating"], 2),
                        "Reviews": x["review_count"],
                        "Average stay (nights)": round(x["average_stay"], 1),
                    }
                    for x in agg
                ]
            )
            st.dataframe(agg_df, use_container_width=True, hide_index=True)
        else:
            st.info("Add reviews to see aggregation results.")
    except PyMongoError as exc:
        st.error(f"Aggregation failed: {exc}")


# ----------------------------- ANALYTICS -----------------------------

elif page == "Analytics":
    st.subheader("📈 SQL Analytics and Seasonal Trends")

    a, b = st.columns(2)
    with a:
        start_date = st.date_input("Analysis start date", value=date.today() - timedelta(days=180))
    with b:
        end_date = st.date_input("Analysis end date", value=date.today() + timedelta(days=180))

    if end_date <= start_date:
        st.error("End date must be after start date.")
    else:
        # Average Daily Rate = revenue from paid payments / paid room nights.
        adr_df = query_df(
            conn,
            """
            SELECT COALESCE(SUM(p.amount),0) AS paid_revenue,
                   COALESCE(SUM(DATEDIFF(b.check_out,b.check_in)),0) AS room_nights
            FROM bookings b
            JOIN payments p ON p.booking_id=b.booking_id
            WHERE p.payment_status='Paid'
              AND b.booking_status <> 'Cancelled'
              AND b.check_in >= %s AND b.check_out <= %s
            """,
            (start_date, end_date),
        )
        paid_revenue = float(adr_df.iloc[0]["paid_revenue"])
        room_nights = int(adr_df.iloc[0]["room_nights"])
        adr = paid_revenue / room_nights if room_nights else 0

        cancel_df = query_df(
            conn,
            """
            SELECT COUNT(*) AS total,
                   SUM(booking_status='Cancelled') AS cancelled
            FROM bookings
            WHERE booking_date >= %s AND booking_date < DATE_ADD(%s, INTERVAL 1 DAY)
            """,
            (start_date, end_date),
        )
        total_bookings = int(cancel_df.iloc[0]["total"] or 0)
        cancelled = int(cancel_df.iloc[0]["cancelled"] or 0)
        cancellation_rate = cancelled / total_bookings * 100 if total_bookings else 0

        x1, x2, x3 = st.columns(3)
        x1.metric("Paid revenue in range", money(paid_revenue))
        x2.metric("Average Daily Rate (ADR)", money(adr))
        x3.metric("Cancellation rate", f"{cancellation_rate:.1f}%")

        monthly = query_df(
            conn,
            """
            SELECT DATE_FORMAT(b.check_in,'%Y-%m') AS month,
                   COUNT(*) AS bookings,
                   SUM(b.booking_status='Cancelled') AS cancellations
            FROM bookings b
            WHERE b.check_in >= %s AND b.check_in < %s
            GROUP BY DATE_FORMAT(b.check_in,'%Y-%m')
            ORDER BY month
            """,
            (start_date, end_date),
        )
        if not monthly.empty:
            fig = px.bar(
                monthly, x="month", y="bookings",
                title="Bookings by month",
                labels={"month": "Month", "bookings": "Number of bookings"},
            )
            st.plotly_chart(fig, use_container_width=True)
        else:
            st.info("No bookings found in the selected date range.")

        revenue_type = query_df(
            conn,
            """
            SELECT rt.type_name,
                   COALESCE(SUM(p.amount),0) AS revenue
            FROM room_types rt
            LEFT JOIN rooms r ON r.room_type_id=rt.room_type_id
            LEFT JOIN bookings b ON b.room_id=r.room_id
            LEFT JOIN payments p ON p.booking_id=b.booking_id
                AND p.payment_status='Paid'
            GROUP BY rt.room_type_id,rt.type_name
            ORDER BY revenue DESC
            """,
        )
        if not revenue_type.empty:
            fig = px.bar(
                revenue_type, x="type_name", y="revenue",
                title="Revenue by room type",
                labels={"type_name": "Room type", "revenue": "Revenue (₹)"},
            )
            st.plotly_chart(fig, use_container_width=True)

        st.markdown("#### Monthly occupancy estimate")
        st.caption(
            "Occupancy is calculated as occupied room-days divided by available "
            "room-days for each calendar month in the selected period."
        )
        occupancy_sql = query_df(
            conn,
            """
            SELECT
              DATE_FORMAT(d.day_date,'%Y-%m') AS month,
              COUNT(DISTINCT CONCAT(b.room_id,'-',d.day_date)) AS occupied_room_days,
              (SELECT COUNT(*) FROM rooms WHERE room_status='Available')
                * COUNT(DISTINCT d.day_date) AS available_room_days
            FROM (
                SELECT DATE_ADD(%s, INTERVAL seq DAY) AS day_date
                FROM (
                    SELECT a.N + b.N * 10 + c.N * 100 AS seq
                    FROM
                      (SELECT 0 N UNION SELECT 1 UNION SELECT 2 UNION SELECT 3 UNION SELECT 4
                       UNION SELECT 5 UNION SELECT 6 UNION SELECT 7 UNION SELECT 8 UNION SELECT 9) a
                    CROSS JOIN
                      (SELECT 0 N UNION SELECT 1 UNION SELECT 2 UNION SELECT 3 UNION SELECT 4
                       UNION SELECT 5 UNION SELECT 6 UNION SELECT 7 UNION SELECT 8 UNION SELECT 9) b
                    CROSS JOIN
                      (SELECT 0 N UNION SELECT 1 UNION SELECT 2 UNION SELECT 3 UNION SELECT 4
                       UNION SELECT 5 UNION SELECT 6 UNION SELECT 7 UNION SELECT 8 UNION SELECT 9) c
                ) nums
                WHERE DATE_ADD(%s, INTERVAL seq DAY) < %s
            ) d
            LEFT JOIN bookings b
              ON d.day_date >= b.check_in AND d.day_date < b.check_out
             AND b.booking_status IN ('Booked','Checked-in','Checked-out')
            GROUP BY DATE_FORMAT(d.day_date,'%Y-%m')
            ORDER BY month
            """,
            (start_date, start_date, end_date),
        )
        if not occupancy_sql.empty:
            occupancy_sql["occupancy_rate"] = occupancy_sql.apply(
                lambda row: (
                    row["occupied_room_days"] / row["available_room_days"] * 100
                    if row["available_room_days"] else 0
                ),
                axis=1,
            )
            fig = px.line(
                occupancy_sql, x="month", y="occupancy_rate", markers=True,
                title="Monthly occupancy rate (%)",
                labels={"month": "Month", "occupancy_rate": "Occupancy (%)"},
            )
            st.plotly_chart(fig, use_container_width=True)

        st.markdown("#### Cancellation summary")
        st.dataframe(
            query_df(
                conn,
                """
                SELECT booking_status, COUNT(*) AS booking_count
                FROM bookings
                WHERE check_in >= %s AND check_in < %s
                GROUP BY booking_status
                """,
                (start_date, end_date),
            ),
            use_container_width=True,
            hide_index=True,
        )


# ----------------------------- FOOTER -----------------------------

st.divider()
st.caption(
    "StayEase Hospitality | Academic database project | "
    "MySQL relational database + MongoDB guest reviews + Python analytics"
)
