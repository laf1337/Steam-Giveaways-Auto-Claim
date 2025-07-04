from selenium import webdriver
from selenium.webdriver.edge.service import Service
from selenium.webdriver.edge.options import Options
from webdriver_manager.microsoft import EdgeChromiumDriverManager
from bs4 import BeautifulSoup
import time

options = Options()
options.add_argument("--disable-gpu")
options.add_argument("--no-sandbox")

# Запускаем Edge
driver = webdriver.Edge(service=Service(EdgeChromiumDriverManager().install()), options=options)
with open("sales.csv", "w", encoding="utf-8-sig") as file:
    file.write("Название;Цена;Скидка;Максимальная скидка?\n")
    for page in range(1,6):  # you can change for ur count of pages
        driver.get(f"https://gg.deals/games/?page={page}")
        time.sleep(5)

        html = driver.page_source
        soup = BeautifulSoup(html, "lxml")
        data = soup.find_all("div", class_="game-info-wrapper d-flex column-wrapper")
        for game_collum in data:
            # находим название
            game_title = game_collum.find("div", class_="game-info-title title")
            game_name = game_title.find("a", class_="title-inner").text
            # находим цену 
            game_pricedata = game_collum.find("div", class_="shop-price-wrapper shop-price-all")
            game_price_col = game_pricedata.find("span", class_="price-inner numeric") if game_pricedata else None
            game_price = game_price_col.text if game_price_col else "No price"
            # находим скидку
            sale_tag = game_pricedata.find("span", class_="discount label") if game_pricedata else None
            game_sale = sale_tag.text if sale_tag else "no discount"
            # Узнаем lowest price или нет 
            low_price = game_pricedata.find("span", class_="historical label tippy-initialized") if game_pricedata else None
            is_low_price = low_price.text if low_price else ""
            file.write(f"{game_name};{game_price};{game_sale};{is_low_price}\n")
        time.sleep(2)
driver.quit()
