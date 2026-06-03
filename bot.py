import asyncio
import json
import logging
import os
import random
import sys
from datetime import datetime

import requests
from openai import OpenAI
from playwright.async_api import async_playwright, expect, TimeoutError as PWTimeout

import config

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%H:%M:%S",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler("bot.log", encoding="utf-8"),
    ],
)
log = logging.getLogger(__name__)

TEST_MODE = "--test" in sys.argv


def telegram(msg: str) -> None:
    token = getattr(config, "TELEGRAM_BOT_TOKEN", "")
    if not token or token.startswith("YOUR"):
        log.warning("Telegram not configured.")
        return
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": config.TELEGRAM_CHAT_ID, "text": msg},
            timeout=10,
        )
        if not r.ok:
            log.warning("Telegram error: %s", r.text)
    except Exception as e:
        log.warning("Telegram send failed: %s", e)


async def ai_fill_kontakt(page) -> bool:
    key = getattr(config, "DEEPSEEK_API_KEY", "") or ""
    if not key or key.startswith("YOUR"):
        log.warning("[AI] DEEPSEEK_API_KEY not set.")
        return False

    log.info("[AI] Scanning form fields.")

    fields = await page.evaluate(r"""
        () => {
            const els = document.querySelectorAll(
                'input:not([type="hidden"]), textarea, select'
            );
            return Array.from(els).map((el, i) => {
                let label = '';
                if (el.id) {
                    const lbl = document.querySelector(`label[for="${el.id}"]`);
                    if (lbl) label = lbl.innerText.trim();
                }
                if (!label) label = el.getAttribute('aria-label') || '';
                if (!label) {
                    const closest = el.closest('label');
                    if (closest) label = closest.innerText.trim();
                }
                if (!label && el.placeholder) label = el.placeholder;
                if (!label) label = el.name || el.id || '';

                let options = null;
                if (el.tagName.toLowerCase() === 'select') {
                    options = Array.from(el.options).map(o => ({
                        value: o.value,
                        text: o.textContent.trim(),
                    }));
                }

                let nearby = '';
                const parent = el.closest('fieldset, .form-group, .field, div');
                if (parent) {
                    const legend = parent.querySelector('legend');
                    if (legend) nearby = legend.innerText.trim();
                }

                return {
                    index: i,
                    label,
                    nearby,
                    placeholder: el.placeholder || '',
                    id: el.id || '',
                    name: el.name || '',
                    type: (el.type || el.tagName).toLowerCase(),
                    required: !!el.required,
                    maxlength: el.maxLength > 0 ? el.maxLength : null,
                    pattern: el.pattern || '',
                    options,
                };
            });
        }
    """)

    log.info("[AI] Found %d fields.", len(fields))
    if not fields:
        return False

    person = {}
    if config.FIRST_NAME:
        person["first_name"] = config.FIRST_NAME
    if config.LAST_NAME:
        person["last_name"] = config.LAST_NAME
    if config.EMAIL:
        person["email"] = config.EMAIL
    if config.PHONE:
        person["phone"] = config.PHONE
    if getattr(config, "DATE_OF_BIRTH", ""):
        person["date_of_birth_dd_mm_yyyy"] = config.DATE_OF_BIRTH
    if getattr(config, "BIRTH_COUNTRY", ""):
        person["birth_country"] = config.BIRTH_COUNTRY
    if getattr(config, "BIRTH_PLACE", ""):
        person["birth_place"] = config.BIRTH_PLACE
    if getattr(config, "NATIONALITY", ""):
        person["nationality"] = config.NATIONALITY
    if getattr(config, "PASSPORT_NUMBER", ""):
        person["passport_number"] = config.PASSPORT_NUMBER
    if getattr(config, "ADDRESS_STREET", ""):
        person["address_street"] = config.ADDRESS_STREET
    if getattr(config, "ADDRESS_ZIP", ""):
        person["address_zip"] = config.ADDRESS_ZIP
    if getattr(config, "ADDRESS_CITY", ""):
        person["address_city"] = config.ADDRESS_CITY
    if getattr(config, "NOTE", ""):
        person["note_or_reason_german"] = config.NOTE

    upload_path = getattr(config, "EMERGENCY_DOCUMENT_PATH", "") or ""
    has_file = bool(upload_path) and os.path.isfile(upload_path)
    if has_file:
        person["emergency_document_available"] = "yes"

    file_rule = (
        f'- For type=file: action="upload", value="{upload_path}".'
        if has_file
        else "- No document to upload."
    )

    prompt = f"""You fill a German government appointment form (KVR Munich, emergency residence permit).

Use ONLY these person data (do not invent):
{json.dumps(person, ensure_ascii=False, indent=2)}

Form fields on the page:
{json.dumps(fields, ensure_ascii=False, indent=2)}

Return a JSON array only. Format:
[{{"selector": "#id or [name=...]", "value": "...", "action": "fill|select|check|upload"}}]

Rules:
- text/email/tel: action fill
- textarea (Bemerkung, Begrundung, Anmerkung): fill with note_or_reason_german if present
- type=date: fill as YYYY-MM-DD
- select: action select, value must be an option value from the field
- checkbox/radio (privacy, terms): action check, value true
{file_rule}
- Skip captcha and unknown fields
- Required fields must be filled when data exists

JSON array only, no markdown."""

    try:
        client = OpenAI(api_key=key, base_url="https://api.deepseek.com")
        response = client.chat.completions.create(
            model="deepseek-chat",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.0,
            max_tokens=2000,
        )
        raw = response.choices[0].message.content.strip()
        log.info("[AI] Response received (%d chars).", len(raw))
    except Exception as e:
        log.error("[AI] API error: %s", e)
        return False

    cleaned = raw
    if "```" in cleaned:
        parts = cleaned.split("```")
        if len(parts) >= 2:
            cleaned = parts[1]
            if cleaned.startswith("json"):
                cleaned = cleaned[4:]
            cleaned = cleaned.strip()
    s, e = cleaned.find("["), cleaned.rfind("]")
    if s >= 0 and e > s:
        cleaned = cleaned[s : e + 1]

    try:
        instructions = json.loads(cleaned)
    except Exception as ex:
        log.error("[AI] JSON parse error: %s", ex)
        return False

    filled_count = 0
    for item in instructions:
        sel = item.get("selector", "")
        val = item.get("value", "")
        action = (item.get("action") or "fill").lower()
        if not sel:
            continue
        try:
            el = page.locator(sel).first
            if not await el.count():
                log.warning("[AI] Element not found: %s", sel)
                continue
            await el.scroll_into_view_if_needed()

            if action == "select":
                await el.select_option(value=str(val))
            elif action == "check" or val == "check":
                await el.check()
            elif action == "upload":
                if not os.path.isfile(val):
                    log.warning("[AI] File not found: %s", val)
                    continue
                await el.set_input_files(val)
                await page.wait_for_timeout(1500)
            else:
                await el.fill(str(val))

            await page.wait_for_timeout(250)
            filled_count += 1
            log.info("[AI] Applied %s (%s)", sel, action)
        except Exception as e:
            log.warning("[AI] Failed %s: %s", sel, e)

    log.info("[AI] Applied %d/%d instructions.", filled_count, len(instructions))
    return filled_count > 0


async def wait(page, min_s=1.0, max_s=2.5):
    await page.wait_for_timeout(int(random.uniform(min_s, max_s) * 1000))


async def dismiss_cookies(page):
    try:
        btn = page.locator(
            'button:has-text("Accept all"), button:has-text("Alle akzeptieren")'
        )
        if await btn.count():
            await btn.first.click(timeout=3000)
            await wait(page)
    except Exception:
        pass


async def step_leistung(page) -> None:
    log.info("Step 1/4 Leistung")

    await page.wait_for_selector('[role="combobox"]', timeout=20000)
    await dismiss_cookies(page)

    opt = page.locator(f'[role="option"]:has-text("{config.SERVICE_NAME}")')
    combobox = page.locator('[role="combobox"]').first
    selected = False

    try:
        await combobox.click()
        await page.wait_for_timeout(800)
        await page.keyboard.type("Notfall-Hilfe", delay=60)
        await page.wait_for_timeout(1000)
        if await opt.count():
            await opt.first.click(timeout=5000)
            selected = True
            log.info("Service selected (keyboard).")
    except Exception as e:
        log.warning("Dropdown method 1 failed: %s", e)

    if not selected:
        try:
            await combobox.click()
            await page.wait_for_timeout(1000)
            await opt.first.scroll_into_view_if_needed()
            await opt.first.click(timeout=8000)
            selected = True
            log.info("Service selected (direct).")
        except Exception as e:
            log.warning("Dropdown method 2 failed: %s", e)

    if not selected:
        await page.evaluate("""
            const options = document.querySelectorAll('[role="option"]');
            for (const el of options) {
                if (el.textContent.includes('Notfall-Hilfe Aufenthaltstitel')) {
                    el.click(); break;
                }
            }
        """)
        log.info("Service selected (JS).")

    await wait(page, 1.0, 1.5)

    log.info("Waiting for bot check widget.")
    try:
        await page.wait_for_selector(
            'label:has-text("Ich bin kein Bot."), [role="checkbox"]',
            state="visible",
            timeout=15000,
        )
    except PWTimeout:
        log.warning("Bot check widget not found, continuing.")

    await wait(page, 1.5, 2.5)

    bot_clicked = False
    for sel in [
        'label:has-text("Ich bin kein Bot.")',
        '[role="checkbox"]',
        'input[type="checkbox"]',
    ]:
        try:
            el = page.locator(sel).first
            if await el.count():
                await el.scroll_into_view_if_needed()
                await el.click(timeout=5000)
                log.info("Bot check clicked.")
                bot_clicked = True
                break
        except Exception:
            continue

    if not bot_clicked:
        log.warning("Bot check could not be clicked.")

    log.info("Waiting for bot verification (max 180s).")
    weiter = page.locator('button:has-text("Weiter")').last
    try:
        await expect(weiter).to_be_enabled(timeout=180000)
        log.info("Weiter enabled, clicking.")
    except Exception:
        log.warning("Bot verification did not finish in 180s.")
        raise RuntimeError("BOT_CHECK_TIMEOUT")

    try:
        await weiter.click(timeout=3000)
        log.info("Weiter clicked.")
    except Exception as e:
        log.warning("Weiter click failed: %s", e)
        raise RuntimeError("WEITER_CLICK_FAILED")

    try:
        await page.locator(
            ':text("Aktuell ist kein Termin"), '
            ':text("Ruppertstraße"), '
            ':text("Servicestelle"), '
            'h2:has-text("Ort")'
        ).first.wait_for(state="attached", timeout=15000)
        log.info("On Termin page.")
    except PWTimeout:
        if await page.locator(':text("Schritt 2")').count() > 0:
            log.info("On Termin page (step indicator).")
        else:
            raise RuntimeError("Termin page did not load after Weiter.")


async def step_termin_check(page) -> bool:
    log.info("Step 2/4 Termin")

    if TEST_MODE:
        log.info("[TEST] Treating as slot available.")
        return True

    no_slot_locators = [
        page.get_by_text("Aktuell ist kein Termin"),
        page.get_by_text("kein Termin verfügbar"),
        page.get_by_text("Wann gibt es neue Termine"),
    ]
    real_slot = page.locator(
        'button[data-date]:not([disabled]),'
        ' [role="gridcell"]:not([aria-disabled="true"]) button:not([disabled]),'
        ' [role="radio"]:not([disabled]),'
        ' [role="option"]:not([aria-disabled="true"])'
    )

    no_slot_found = False
    real_slot_found = False
    tick = 0
    for tick in range(30):
        for loc in no_slot_locators:
            if await loc.count():
                no_slot_found = True
                break
        if no_slot_found:
            break
        if await real_slot.count():
            real_slot_found = True
            break
        await page.wait_for_timeout(400)

    if no_slot_found:
        log.info("No slot (%.1fs).", (tick + 1) * 0.4)
        return False

    if not real_slot_found:
        log.warning("Could not detect slot state, assuming no slot.")
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        await page.screenshot(path=f"termin_unknown_{ts}.png")
        return False

    log.info("SLOT FOUND, booking.")
    telegram(
        "KVR BOT: Appointment slot found.\n"
        "Starting automatic booking.\n"
        f"{config.BOOKING_URL}"
    )

    ts_slot = datetime.now().strftime("%Y%m%d_%H%M%S")
    await page.screenshot(path=f"slot_seen_{ts_slot}.png", full_page=True)

    candidates = await page.evaluate("""
        () => {
            const sels = [
                'button[data-date]:not([disabled])',
                '[role="gridcell"]:not([aria-disabled="true"]) button:not([disabled])',
                'td:not([class*="disabled"]) button:not([disabled])',
            ];
            const seen = new Set();
            const out = [];
            for (const sel of sels) {
                document.querySelectorAll(sel).forEach((el) => {
                    if (seen.has(el)) return;
                    seen.add(el);
                    out.push({
                        index: out.length,
                        dataDate: el.getAttribute('data-date') || '',
                        ariaLbl: el.getAttribute('aria-label') || '',
                        text: el.textContent.trim(),
                    });
                });
            }
            return out;
        }
    """)
    log.info("Found %d day candidates.", len(candidates))

    def parse_date(c):
        s = c.get("dataDate") or ""
        for fmt in ["%Y-%m-%d", "%d.%m.%Y", "%Y/%m/%d"]:
            try:
                return datetime.strptime(s, fmt)
            except Exception:
                continue
        return None

    parsed = [(c, parse_date(c)) for c in candidates]
    have_date = [(c, d) for c, d in parsed if d is not None]
    if have_date:
        have_date.sort(key=lambda x: x[1])
        chosen = have_date[0][0]
        log.info("Earliest day: %s", chosen.get("dataDate") or chosen.get("text"))
    else:
        chosen = candidates[0]
        log.info("Using first DOM day element.")

    try:
        if chosen.get("dataDate"):
            day_loc = page.locator(f'[data-date="{chosen["dataDate"]}"]').first
            await day_loc.scroll_into_view_if_needed()
            await day_loc.click()
        else:
            await page.evaluate(f"""
                (() => {{
                    const sels = [
                        'button[data-date]:not([disabled])',
                        '[role="gridcell"]:not([aria-disabled="true"]) button:not([disabled])',
                        'td:not([class*="disabled"]) button:not([disabled])',
                    ];
                    const seen = new Set();
                    let i = 0;
                    for (const sel of sels) {{
                        for (const el of document.querySelectorAll(sel)) {{
                            if (seen.has(el)) continue;
                            seen.add(el);
                            if (i === {chosen['index']}) {{ el.click(); return; }}
                            i++;
                        }}
                    }}
                }})()
            """)
        log.info("Day selected.")
    except Exception as e:
        log.warning("Day click failed: %s, using fallback.", e)
        await real_slot.first.click(force=True)

    await wait(page, 1.0, 2.0)

    time_candidates = await page.evaluate("""
        () => {
            const out = [];
            document.querySelectorAll(
                '[role="radio"]:not([disabled]), button[data-time]:not([disabled]), [data-time]:not([disabled])'
            ).forEach(el => {
                out.push({
                    dataTime: el.getAttribute('data-time') || '',
                    text: el.textContent.trim(),
                });
            });
            return out;
        }
    """)

    if time_candidates:
        time_candidates.sort(key=lambda c: c.get("dataTime") or c.get("text") or "")
        chosen_time = time_candidates[0]
        log.info("Earliest time: %s", chosen_time.get("dataTime") or chosen_time.get("text"))
        try:
            if chosen_time.get("dataTime"):
                t_loc = page.locator(f'[data-time="{chosen_time["dataTime"]}"]').first
                await t_loc.click()
            else:
                first_t = page.locator(
                    '[role="radio"]:not([disabled]), button[data-time]:not([disabled])'
                ).first
                await first_t.click()
            log.info("Time selected.")
        except Exception as e:
            log.warning("Time click failed: %s", e)
        await wait(page, 0.8, 1.5)

    weiter = page.locator('button:has-text("Weiter")').last
    try:
        await weiter.wait_for(state="visible", timeout=6000)
    except PWTimeout:
        pass
    try:
        await weiter.click(timeout=3000)
    except Exception:
        await weiter.click(force=True)
    log.info("Proceeding to Kontakt.")
    await page.wait_for_timeout(2500)
    return True


async def step_kontakt(page) -> None:
    log.info("Step 3/4 Kontakt")
    await page.wait_for_timeout(1500)

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    await page.screenshot(path=f"kontakt_{ts}.png", full_page=True)

    ai_ok = await ai_fill_kontakt(page)

    if not ai_ok:
        log.info("Fallback: label matching.")
        field_map = {
            "first_name": (["Vorname", "First name", "First Name"], config.FIRST_NAME),
            "last_name": (["Nachname", "Last name", "Name", "Familienname"], config.LAST_NAME),
            "email": (["E-Mail", "Email", "E-Mail-Adresse"], config.EMAIL),
            "phone": (["Telefon", "Phone", "Mobilnummer", "Handynummer"], config.PHONE),
        }
        for field_key, (labels, value) in field_map.items():
            if not value:
                continue
            for lbl in labels:
                try:
                    loc = page.get_by_label(lbl, exact=False)
                    if await loc.count():
                        await loc.first.fill(value)
                        await wait(page, 0.3, 0.7)
                        log.info("Filled %s via '%s'.", field_key, lbl)
                        break
                except Exception:
                    continue

    weiter = page.locator('button:has-text("Weiter")').last
    try:
        await weiter.wait_for(state="visible", timeout=8000)
    except PWTimeout:
        pass
    await weiter.click(force=True)
    await page.wait_for_timeout(2000)
    log.info("Kontakt submitted.")


async def step_ubersicht(page) -> None:
    log.info("Step 4/4 Uebersicht")
    await page.wait_for_timeout(1500)

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    await page.screenshot(path=f"ubersicht_{ts}.png", full_page=True)

    checkboxes = page.locator(
        'input[type="checkbox"]:not(:checked),'
        ' [role="checkbox"]:not([aria-checked="true"])'
    )
    n = await checkboxes.count()
    for i in range(n):
        try:
            cb = checkboxes.nth(i)
            await cb.scroll_into_view_if_needed()
            await cb.click(force=True)
            await wait(page, 0.4, 0.8)
        except Exception as e:
            log.warning("Checkbox %d: %s", i, e)

    if config.DRY_RUN:
        log.info("DRY_RUN=True, submit skipped.")
        return

    submit_keywords = [
        "Termin buchen", "Buchen", "Bestätigen", "Absenden", "Verbindlich", "buchen"
    ]
    submitted = False
    for kw in submit_keywords:
        btn = page.locator(f'button:has-text("{kw}")').last
        if await btn.count():
            try:
                await btn.wait_for(state="visible", timeout=5000)
            except PWTimeout:
                pass
            try:
                await btn.click(force=True, timeout=5000)
                submitted = True
                log.info("Submit clicked: %s", kw)
                break
            except Exception as e:
                log.warning("Submit '%s' failed: %s", kw, e)

    if not submitted:
        await page.evaluate("""
            const btns = [...document.querySelectorAll('button[type=submit], button')]
                .filter(b => !b.disabled);
            if (btns.length) btns[btns.length - 1].click();
        """)
        submitted = True
        log.info("Submit via JS fallback.")

    if not submitted:
        telegram("KVR BOT: Submit button not found. Check manually.")
        return

    await page.wait_for_timeout(3000)

    ts2 = datetime.now().strftime("%Y%m%d_%H%M%S")
    await page.screenshot(path=f"confirmed_{ts2}.png", full_page=True)

    telegram(
        "KVR BOT: Appointment booked.\n\n"
        f"Name: {config.FIRST_NAME} {config.LAST_NAME}\n"
        f"Email: {config.EMAIL}\n"
        f"Time: {datetime.now().strftime('%d.%m.%Y %H:%M:%S')}\n\n"
        f"Screenshot: confirmed_{ts2}.png"
    )


async def main() -> None:
    mode = "[TEST]" if TEST_MODE else f"[DRY_RUN={config.DRY_RUN}]"
    log.info("KVR Munich appointment bot %s", mode)
    log.info("Poll interval: %s-%ss", config.MIN_DELAY_SECONDS, config.MAX_DELAY_SECONDS)

    attempt = 0
    async with async_playwright() as pw:
        context = await pw.chromium.launch_persistent_context(
            user_data_dir="./browser_data",
            headless=config.HEADLESS,
            args=["--disable-blink-features=AutomationControlled"],
            viewport={"width": 1280, "height": 900},
            locale="de-DE",
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
        )
        await context.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
        )
        page = context.pages[0] if context.pages else await context.new_page()

        consecutive_timeouts = 0

        while True:
            attempt += 1
            log.info("Attempt #%d", attempt)

            try:
                await page.goto(
                    config.BOOKING_URL,
                    wait_until="domcontentloaded",
                    timeout=30000,
                )
                await wait(page, 1.5, 2.5)

                await step_leistung(page)
                slot_found = await step_termin_check(page)

                consecutive_timeouts = 0

                if not slot_found:
                    delay = random.uniform(
                        config.MIN_DELAY_SECONDS, config.MAX_DELAY_SECONDS
                    )
                    log.info("No slot, waiting %.0fs.", delay)
                    await asyncio.sleep(delay)
                    continue

                await step_kontakt(page)
                await step_ubersicht(page)
                log.info("Done.")
                break

            except RuntimeError as e:
                consecutive_timeouts += 1
                cooldown = min(20 + consecutive_timeouts * 15, 90)
                log.warning("%s (streak %d), cooldown %ds.", e, consecutive_timeouts, cooldown)
                await asyncio.sleep(cooldown)

            except PWTimeout as e:
                log.error("Timeout: %s", e)
                await asyncio.sleep(20)
            except Exception as e:
                log.error("Error: %s", e, exc_info=True)
                await asyncio.sleep(20)

        await context.close()
    log.info("Bot stopped.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Stopped (Ctrl+C).")
