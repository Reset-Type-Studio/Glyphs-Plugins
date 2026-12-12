# -*- coding: utf-8 -*-
# Copyright © 2026 Fernando Díaz & Reset Type Studio. All rights reserved.
# Free to use. Not to be modified or sold. See LICENSE.txt.
"""Sample texts for the RST Preview window.

Pangrams are listed here. Longer proofing texts are the .txt files of the
"texts" folder next to this file: every .txt found there is offered in the
"Sample text" menu under its file name, so texts can be added by dropping
files in. Lines that start with "#" at the top of a file are a heading and are
left out.
"""
from __future__ import division, print_function, unicode_literals

import io
import os
import unicodedata

# (language, pangram), in the order of the menu
PANGRAMS = [
	("Bulgarian", "Ах, чудна българска земьо, полюшвай цъфтящи жита."),
	("Catalan", "Jove xef, porti whisky amb quinze glaçons d’hidrogen, coi!"),
	("Croatian", "Gojazni đačić s biciklom drži hmelj i finu vatu u džepu nošnje."),
	("Czech", "Příliš žluťoučký kůň úpěl ďábelské ódy."),
	("Danish", "Quizdeltagerne spiste jordbær med fløde, mens cirkusklovnen Walther spillede på xylofon."),
	("Dutch", "Pa’s wijze lynx bezag vroom het fikse aquaduct."),
	("English", "The quick brown fox jumps over the lazy dog."),
	("Estonian", "Põdur Zagrebi tšellomängija-följetonist Ciqo külmetas kehvas garaažis."),
	("Finnish", "Albert osti fagotin ja töräytti puhkuvan melodian."),
	("French", "Voix ambiguë d’un cœur qui, au zéphyr, préfère les jattes de kiwis."),
	("German", "Victor jagt zwölf Boxkämpfer quer über den großen Sylter Deich."),
	("Greek", "Ξεσκεπάζω την ψυχοφθόρα βδελυγμία."),
	("Hungarian", "Árvíztűrő tükörfúrógép."),
	("Icelandic", "Kæmi ný öxi hér, ykist þjófum nú bæði víl og ádrepa."),
	("Italian", "Quel vituperabile xenofobo zelante assaggia il whisky ed esclama: alleluja!"),
	("Latvian", "Glāžšķūņa rūķīši dzērumā čiepj Baha koncertflīģeļu vākus."),
	("Lithuanian", "Įlinkdama fechtuotojo špaga sublykčiojusi pragręžė apvalų arbūzą."),
	("Norwegian", "Vår sære Zulu fra badeøya spilte jo whist og quickstep i min taxi."),
	("Polish", "Pchnąć w tę łódź jeża lub ośm skrzyń fig."),
	("Portuguese", "À noite, vovô Kowalsky vê o ímã cair no pé do pinguim queixoso e vovó põe açúcar no chá de tâmaras do jabuti feliz."),
	("Romanian", "Muzicologă în bej vând whisky și tequila, preț fix."),
	("Russian", "Съешь же ещё этих мягких французских булок, да выпей чаю."),
	("Slovak", "Kŕdeľ šťastných ďatľov učí pri ústí Váhu mĺkveho koňa obhrýzať kôru a žrať čerstvé mäso."),
	("Slovenian", "Šerif bo za vajo spet kuhal domače žgance."),
	("Spanish", "El veloz murciélago hindú comía feliz cardillo y kiwi. La cigüeña tocaba el saxofón detrás del palenque de paja."),
	("Swedish", "Flygande bäckasiner söka hwila på mjuka tuvor."),
	("Turkish", "Pijamalı hasta yağız şoföre çabucak güvendi."),
	("Ukrainian", "Чуєш їх, доцю, га? Кумедна ж ти, прощайся без ґольфів!"),
	("Vietnamese", "Do bạch kim rất quý nên sẽ dùng để lắp vô xương."),
]
# One precomposed character per accented letter, as a keyboard would type it.
PANGRAMS = [(language, unicodedata.normalize("NFC", text)) for language, text in PANGRAMS]

TEXTS_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "texts")


def allPangrams():
	"""Every pangram, one per line."""
	return "\n".join(text for language, text in PANGRAMS)


def proofingTexts():
	"""[(title, text)] for the .txt files of the texts folder, by file name."""
	result = []
	try:
		names = sorted(os.listdir(TEXTS_FOLDER), key=lambda name: name.lower())
	except OSError:
		return result
	for name in names:
		title, extension = os.path.splitext(name)
		if extension.lower() != ".txt" or name.startswith("."):
			continue
		try:
			with io.open(os.path.join(TEXTS_FOLDER, name), encoding="utf-8") as handle:
				lines = handle.read().replace("\r\n", "\n").replace("\r", "\n").split("\n")
		except (OSError, UnicodeError):
			continue
		while lines and (lines[0].startswith("#") or not lines[0].strip()):
			lines.pop(0)
		text = "\n".join(lines).strip()
		if text:
			result.append((title, text))
	return result
