"""The same bot with a shorter prompt that omits the shop's policies."""

from agents.shop_bot import BUILDS, ShopBot

version = "1.1"
agent = ShopBot(BUILDS[version])
