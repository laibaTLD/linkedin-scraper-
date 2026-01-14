import os
import random
import asyncio
import json
import re
import urllib.parse
import pandas as pd
from playwright.async_api import async_playwright
from playwright_stealth import Stealth
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# --- CONFIGURATION ---
LINKEDIN_USERNAME = os.getenv("LINKEDIN_USERNAME")
LINKEDIN_PASSWORD = os.getenv("LINKEDIN_PASSWORD")
USER_DATA_DIR = os.path.join(os.getcwd(), "user_data")
HEADLESS = False  # Set to True for production scraping
# ---------------------

async def human_delay(min_sec=1, max_sec=3):
    """Simulates human-like waiting."""
    await asyncio.sleep(random.uniform(min_sec, max_sec))

async def get_text(page, selector):
    """Safely get text from a selector."""
    try:
        element = await page.wait_for_selector(selector, timeout=5000)
        return (await element.inner_text()).strip()
    except:
        return "N/A"

def save_to_excel(data, filename="scraped_companies.xlsx"):
    """Saves the scraped data to an Excel file."""
    try:
        df = pd.DataFrame(data)
        df.to_excel(filename, index=False)
        print(f"[+] Data successfully saved to {filename}")
    except Exception as e:
        print(f"[!] Error saving to Excel: {e}")

async def ensure_logged_in(browser_context):
    """Checks if the session is still active, otherwise logs in."""
    page = await browser_context.new_page()
    page.set_default_navigation_timeout(60000) # 60 seconds
    await Stealth().apply_stealth_async(page)
    
    print("[*] Checking login status...")
    await page.goto("https://www.linkedin.com/feed/", wait_until="domcontentloaded")
    
    # Wait for either the feed content or a redirect to login
    try:
        await page.wait_for_function(
            "() => window.location.href.includes('feed') || window.location.href.includes('login') || window.location.href.includes('authwall') || window.location.href.includes('checkpoint')",
            timeout=10000
        )
    except:
        pass

    await asyncio.sleep(2)
    
    # --- DETECTION LOGIC ---
    is_logged_in = "feed" in page.url
    if not is_logged_in:
        # Check for the existence of the 'me' menu as a fallback
        me_icon = await page.query_selector(".global-nav__me")
        if me_icon:
            is_logged_in = True

    if not is_logged_in:
        print("[!] Not logged in. Initiating login flow...")
        
        # Navigate to login page if we're not already there
        if "login" not in page.url:
            await page.goto("https://www.linkedin.com/login", wait_until="domcontentloaded")
            await asyncio.sleep(2)
        
        if not LINKEDIN_USERNAME or not LINKEDIN_PASSWORD:
            print("[!] Error: LINKEDIN_USERNAME or LINKEDIN_PASSWORD not set in .env")
            return None
            
        print("[*] Looking for login fields...")
        # Try multiple common selectors for the username/password fields
        username_selectors = ['input[id="username"]', 'input[name="session_key"]', 'input[type="text"]']
        password_selectors = ['input[id="password"]', 'input[name="session_password"]', 'input[type="password"]']
        
        username_field = None
        for selector in username_selectors:
            try:
                username_field = await page.wait_for_selector(selector, timeout=5000)
                if username_field:
                    await page.fill(selector, LINKEDIN_USERNAME)
                    break
            except:
                continue
        
        if not username_field:
            print("[!] Could not find username field. LinkedIn might be showing a different page.")
            print(f"[#] Current URL: {page.url}")
            # Instead of failing, let's wait a bit and see if the user can handle it or if it redirects
            await asyncio.sleep(5)
            if "feed" in page.url:
                print("[+] Redirected to feed automatically!")
                return page
            return None

        await human_delay(1, 2)
        
        password_field = None
        for selector in password_selectors:
            try:
                password_field = await page.query_selector(selector)
                if password_field:
                    await page.fill(selector, LINKEDIN_PASSWORD)
                    break
            except:
                continue
        
        if not password_field:
            print("[!] Could not find password field.")
            return None

        await human_delay(1, 2)
        
        # Find and click the submit button
        submit_selectors = ['button[type="submit"]', '.login__form_action_container button', 'button:has-text("Sign in")']
        submit_clicked = False
        for selector in submit_selectors:
            try:
                if await page.query_selector(selector):
                    await page.click(selector)
                    submit_clicked = True
                    break
            except:
                continue
                
        if not submit_clicked:
            print("[!] Could not find sign-in button.")
            return None
        
        try:
            # Wait for feed or challenge
            print("[*] Waiting for login to complete...")
            await page.wait_for_url("**/feed/**", timeout=20000)
            print("[+] Login successful!")
        except:
            if "checkpoint" in page.url or "challenge" in page.url:
                print("\n" + "!" * 50)
                print("[!] SECURITY CHECKPOINT DETECTED")
                print("[!] Please complete the verification manually in the browser window.")
                print("!" * 50 + "\n")
                while "feed" not in page.url:
                    await asyncio.sleep(2)
                print("[+] Security check passed!")
            else:
                print("[!] Login took too long. Please check the browser.")
                return None
    else:
        print("[+] Already logged in via persistent session.")
    
    return page

async def scrape_company_details(context, company_url):
    """Visits the company 'About' page and extracts details."""
    page = await context.new_page()
    await Stealth().apply_stealth_async(page)
    
    about_url = f"{company_url.rstrip('/')}/about/"
    print(f"[*] Scraping: {about_url}")
    
    try:
        await page.goto(about_url, wait_until="domcontentloaded")
        await asyncio.sleep(4)
        
        # Extract Company Name
        name = await get_text(page, "h1.org-top-card-summary__title")
        
        # Extract Website
        website = "N/A"
        # Try multiple selectors for Website
        for selector in [
            "dt:has-text('Website') + dd",
            "section.org-page-details-module__card-spacing a[href*='http']",
            "a[data-control-name='about_website']"
        ]:
            website_elem = await page.query_selector(selector)
            if website_elem:
                website = (await website_elem.inner_text()).strip()
                break
            
        # Extract Phone
        phone = "N/A"
        for selector in [
            "dt:has-text('Phone') + dd",
            "a[href^='tel:']"
        ]:
            phone_elem = await page.query_selector(selector)
            if phone_elem:
                phone = (await phone_elem.inner_text()).strip()
                break
            
        # Extract Location (Headquarters)
        location = "N/A"
        for selector in [
            "dt:has-text('Headquarters') + dd",
            "dt:has-text('Primary location') + dd",
            ".org-location-card"
        ]:
            location_elem = await page.query_selector(selector)
            if location_elem:
                location = (await location_elem.inner_text()).strip()
                break

        # Email is rarely on LinkedIn about pages directly, 
        # but sometimes found in the description
        description = await get_text(page, "p.break-words")
        email = "N/A"
        # Simple regex check for email in description
        emails = re.findall(r'[a-zA-Z0-9\.\-+_]+@[a-z0-9\.\-+_]+\.[a-z]+', description)
        if emails:
            email = emails[0]

        data = {
            "name": name,
            "website": website,
            "phone": phone,
            "location": location,
            "email": email,
            "url": company_url
        }
        
        print(f"[+] Extracted: {name} | Website: {website}")
        await page.close()
        return data
        
    except Exception as e:
        print(f"[!] Error scraping {company_url}: {e}")
        await page.close()
        return None

async def run_scraper(category, location=""):
    async with async_playwright() as p:
        print(f"[*] Starting Persistent Context in: {USER_DATA_DIR}")
        
        # Launch persistent context
        context = await p.chromium.launch_persistent_context(
            user_data_dir=USER_DATA_DIR,
            headless=HEADLESS,
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0.0.0 Safari/537.36",
            viewport={'width': 1280, 'height': 800}
        )
        
        page = await ensure_logged_in(context)
        if not page:
            await context.close()
            return

        # --- SEARCH AND SCRAPE LOOP ---
        search_query = f"{category} {location}".strip()
        encoded_query = urllib.parse.quote(search_query)
        print(f"[*] Searching for: '{search_query}'")
        
        results = []
        target_count = 30
        page_num = 1
        
        async def save_diagnosis(page, name):
            """Saves a screenshot and HTML for debugging failures."""
            try:
                await page.screenshot(path=f"debug_{name}.png")
                with open(f"debug_{name}.html", "w", encoding="utf-8") as f:
                    f.write(await page.content())
                print(f"[!] Diagnostic info saved as debug_{name}.png and debug_{name}.html")
            except Exception as e:
                print(f"[!] Failed to save diagnosis: {e}")

        while len(results) < target_count:
            search_url = f"https://www.linkedin.com/search/results/companies/?keywords={encoded_query}&page={page_num}"
            print(f"\n[*] --- SCRAPING PAGE {page_num} (Total so far: {len(results)}) ---")
            
            try:
                await page.goto(search_url, wait_until="domcontentloaded")
                await asyncio.sleep(7) # Wait for results to render
                
                # Check for results using multiple possible selectors
                found_container = False
                # discovered stable data attributes in debug HTML:
                # [data-view-name="search-entity-result-universal-template"]
                # div[data-chameleon-result-urn*="urn:li:company:"]
                for selector in [
                    ".reusable-search__result-container", 
                    ".entity-result", 
                    "li.reusable-search__result-container",
                    "[data-view-name='search-entity-result-universal-template']",
                    "div[data-chameleon-result-urn*='urn:li:company:']"
                ]:
                    try:
                        if await page.query_selector(selector):
                            found_container = True
                            print(f"[*] Found results using selector: {selector}")
                            break
                    except:
                        continue
                
                if not found_container:
                    print(f"[!] No search results detected on page {page_num}.")
                    await save_diagnosis(page, f"search_failure_page_{page_num}")
                    break
                
                # Scroll to load links
                print("[*] Scrolling to load company links...")
                for _ in range(3):
                    await page.evaluate("window.scrollBy(0, 1000)")
                    await asyncio.sleep(2)
                
                # Extract Links
                link_selectors = [
                    "a.app-aware-link[href*='/company/']",
                    "a[data-test-app-aware-link][href*='/company/']",
                    ".entity-result__title-text a",
                    ".reusable-search__result-container a"
                ]
                
                page_links = []
                for selector in link_selectors:
                    links = await page.eval_on_selector_all(
                        selector, 
                        "elements => elements.map(e => e.href.split('?')[0])"
                    )
                    page_links.extend(links)
                
                # Filter for valid company links only
                page_links = list(set([l for l in page_links if "linkedin.com/company/" in l and "/life/" not in l]))
                print(f"[+] Found {len(page_links)} companies on page {page_num}.")
                
                if not page_links:
                    print("[!] Results container found but could not extract company links.")
                    await save_diagnosis(page, f"link_extraction_failure_page_{page_num}")
                    break
                
                for link in page_links:
                    if len(results) >= target_count:
                        break
                        
                    # Skip duplicates
                    if any(r['url'] == link for r in results):
                        continue
                        
                    data = await scrape_company_details(context, link)
                    if data:
                        results.append(data)
                        print(f"[✓] {len(results)}/{target_count}: {data['name']}")
                        # Save progress
                        with open("scraped_companies.json", "w") as f:
                            json.dump(results, f, indent=4)
                    
                    # Anti-detection delay
                    await asyncio.sleep(random.uniform(7, 12))
                
                page_num += 1
                if page_num > 10: # Safety break
                    break
                    
            except Exception as e:
                print(f"[!] Error on page {page_num}: {e}")
                await save_diagnosis(page, f"error_page_{page_num}")
                break

        print(f"\n[SUCCESS] Mass Scrape Complete! Total: {len(results)} companies.")
        print("[*] Data saved to scraped_companies.json")
        
        # Save to Excel
        if results:
            save_to_excel(results)
        
        await asyncio.sleep(3)
        await context.close()

if __name__ == "__main__":
    category_input = input("Enter company category to search (e.g., Software Development): ")
    location_input = input("Enter location (e.g., USA, UK, New York) [Optional]: ")
    
    if not category_input:
        category_input = "Software Development"
        
    asyncio.run(run_scraper(category_input, location_input))
