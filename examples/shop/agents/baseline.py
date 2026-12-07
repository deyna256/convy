"""The support bot with the shop's policies and clarification instructions."""

from agents.shop_bot import BUILDS, ShopBot

version = "1.0"
agent = ShopBot(BUILDS[version])
