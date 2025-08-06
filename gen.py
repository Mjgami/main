import multiprocessing
import random
import time
import os
import requests
import logging
from pymongo import MongoClient
from bip_utils import Bip39MnemonicGenerator, Bip39SeedGenerator, Bip44, Bip44Coins, Bip44Changes
from telegram import Bot, Update
from telegram.ext import Updater, CommandHandler, MessageHandler, Filters, CallbackContext
import threading

# === CONFIG ===
TELEGRAM_BOT_TOKEN = '7953492315:AAFkQ-G6IFQR2N5Jhi2oqREBQQMMtTQOC-Q'
OWNER_ID = 6126377611
MONGO_CONNECTIONS = [
    "mongodb+srv://threegamerboiz:TAC5guUfD55zlHEG@cluster1.hhtnggn.mongodb.net/?retryWrites=true&w=majority&appName=Cluster1"
]
DB_NAME = "btc_wallets"
COLLECTION_NAME = "no_balance_wallets"
FOUND_FILE = "found_wallets.txt"
MAX_DOCS_PER_CLUSTER = 500000

# === DB Connections ===
mongo_clients = []
for uri in MONGO_CONNECTIONS:
    mongo_clients.append(MongoClient(uri)[DB_NAME][COLLECTION_NAME])

# === Telegram Bot ===
bot = Bot(token=TELEGRAM_BOT_TOKEN)

# === Logging ===
logging.basicConfig(level=logging.INFO)

# === Wallet Generator ===
def generate_btc_wallet():
    mnemonic = Bip39MnemonicGenerator().FromWordsNumber(12)
    seed_bytes = Bip39SeedGenerator(mnemonic).Generate()
    bip44_mst = Bip44.FromSeed(seed_bytes, Bip44Coins.BITCOIN)
    acct = bip44_mst.Purpose().Coin().Account(0).Change(Bip44Changes.CHAIN_EXT).AddressIndex(0)
    return {
        "mnemonic": str(mnemonic),
        "private_key": acct.PrivateKey().ToWif(),
        "address": acct.PublicKey().ToAddress()
    }

# === Balance Check ===
def get_balance(address, retries=3):
    for _ in range(retries):
        try:
            res = requests.get(f"https://blockchain.info/q/addressbalance/{address}", timeout=5)
            if res.status_code == 200:
                satoshi = int(res.text)
                return satoshi / 1e8
        except Exception:
            time.sleep(1)
    return None

# === Save ===
def save_to_mongo(wallet):
    for i, collection in enumerate(mongo_clients):
        try:
            if collection.count_documents({}) >= MAX_DOCS_PER_CLUSTER:
                continue
            collection.insert_one(wallet)
            return True
        except Exception as e:
            logging.warning(f"DB {i} failed: {e}")
    return False

def save_to_file(wallet):
    with open(FOUND_FILE, "a") as f:
        f.write(f"{wallet}\n")

# === Worker ===
def worker_loop(scanned_addresses):
    while True:
        wallet = generate_btc_wallet()
        addr = wallet["address"]
        if addr in scanned_addresses:
            continue
        scanned_addresses[addr] = True

        balance = get_balance(addr)
        if balance is None:
            continue

        wallet["balance"] = balance

        if balance > 0:
            save_to_file(wallet)
            bot.send_message(chat_id=OWNER_ID, text=f"💰 Found BTC Wallet!\nAddress: {addr}\nPrivKey: {wallet['private_key']}\nBalance: {balance:.8f} BTC\nMnemonic: {wallet['mnemonic']}")
        else:
            save_to_mongo(wallet)

# === Worker Starter ===
def start_workers(num=4, scanned_addresses=None):
    for _ in range(num):
        p = multiprocessing.Process(target=worker_loop, args=(scanned_addresses,))
        p.start()

# === Search ===
def search_wallet(address):
    for collection in mongo_clients:
        try:
            result = collection.find_one({"address": address})
            if result:
                return result
        except:
            continue
    if not os.path.exists(FOUND_FILE):
        return None
    with open(FOUND_FILE, "r") as f:
        for line in f:
            if address in line:
                return eval(line.strip())
    return None

def get_latest_wallets(n=5):
    if not os.path.exists(FOUND_FILE):
        return []
    with open(FOUND_FILE, "r") as f:
        lines = f.readlines()
    return [eval(line.strip()) for line in lines[-n:]]

# === Telegram Handlers ===
def start(update: Update, context: CallbackContext):
    if update.effective_user.id != OWNER_ID:
        return
    update.message.reply_text("Send the BTC address to search:")

def message_handler(update: Update, context: CallbackContext):
    if update.effective_user.id != OWNER_ID:
        return
    address = update.message.text.strip()
    if len(address) < 26 or len(address) > 35:
        update.message.reply_text("❌ Invalid BTC address.")
        return
    result = search_wallet(address)
    if result:
        update.message.reply_text(f"✅ Found!\nAddress: {result['address']}\nPrivate Key: {result['private_key']}\nBalance: {result['balance']}\nMnemonic: {result['mnemonic']}")
    else:
        update.message.reply_text("❌ Address not found in database.")

def give(update: Update, context: CallbackContext):
    if update.effective_user.id != OWNER_ID:
        return
    wallets = get_latest_wallets()
    if not wallets:
        update.message.reply_text("No wallets with balance found yet.")
        return
    msg = "📦 Last 5 found wallets:\n\n"
    for w in wallets:
        msg += f"Address: {w['address']}\nPrivKey: {w['private_key']}\nBalance: {w['balance']:.8f} BTC\n---\n"
    update.message.reply_text(msg)

def download(update: Update, context: CallbackContext):
    if update.effective_user.id != OWNER_ID:
        return
    if os.path.exists(FOUND_FILE):
        with open(FOUND_FILE, "rb") as f:
            update.message.reply_document(document=f, filename="found_wallets.txt")
    else:
        update.message.reply_text("No found wallets yet.")

def run_bot():
    updater = Updater(token=TELEGRAM_BOT_TOKEN, use_context=True)
    dp = updater.dispatcher
    dp.add_handler(CommandHandler("start", start))
    dp.add_handler(CommandHandler("give", give))
    dp.add_handler(CommandHandler("download", download))
    dp.add_handler(MessageHandler(Filters.text & ~Filters.command, message_handler))
    updater.start_polling()
    updater.idle()

# === MAIN ===
if __name__ == "__main__":
    multiprocessing.freeze_support()
    manager = multiprocessing.Manager()
    scanned_addresses = manager.dict()
    globals()["scanned_addresses"] = scanned_addresses

    # Start workers in a thread
    worker_thread = threading.Thread(target=start_workers, args=(multiprocessing.cpu_count(), scanned_addresses))
    worker_thread.daemon = True
    worker_thread.start()

    # Run bot in main thread (so idle() works)
    run_bot()

