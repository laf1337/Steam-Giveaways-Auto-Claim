# GG.deals Discount Parser

Parser of discounts from the site [gg.deals](https://gg.deals).

Saves in `sales.csv`:
- Game name
- Price (if any)
- Discount (if any)
- "Historical minimum" mark, if applicable

Uses:
- `selenium` for loading dynamic content
- `BeautifulSoup` for parsing HTML
- `webdriver_manager` for managing drivers
- `CSV`- output

Example of launch:
pip install -r requirements.txt
python main.py