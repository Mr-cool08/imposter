# Innehållsrapport

Innehållsversion `a1196c2206d4cd2383fdbb1804b8414d156af925e3da44b3e01ff13287feb1aa`.

**Uppfyller innehållsgränserna.** Gränserna är 2000 spelbara begrepp och 100 användbara ordpar, spelbart innehåll i obligatoriska och övriga listade kategorier och inga strukturella fel.

Katalogen innehåller **2439 unika begrepp** och **304 unika ordpar** efter automatisk avdubblering.

## Spelbart innehåll

Tabellen räknar alla kunskapsnivåer. Ett par räknas i en kategori när båda orden ingår där. Par mellan kategorier ingår i totalen och kan användas när båda kategorierna är valda.

| Kategori | Ord | Ledtrådar | Par |
| --- | ---: | ---: | ---: |
| Minecraft (`minecraft`) | 176 | 528 | 14 |
| Fortnite (`fortnite`) | 48 | 144 | 15 |
| Clash Royale (`clash-royale`) | 122 | 366 | 12 |
| Spel (`games`) | 128 | 384 | 10 |
| Vardagsföremål (`everyday`) | 191 | 573 | 25 |
| Teknologi (`technology`) | 190 | 570 | 24 |
| EL (`el`) | 72 | 216 | 34 |
| Mat och dryck (`food`) | 205 | 615 | 35 |
| Djur (`animals`) | 199 | 597 | 33 |
| Natur (`nature`) | 132 | 396 | 10 |
| Sport och fritid (`sports`) | 137 | 411 | 10 |
| Fordon (`vehicles`) | 125 | 375 | 8 |
| Film och serier (`film-tv`) | 128 | 384 | 19 |
| Musik (`music`) | 130 | 390 | 11 |
| Platser och resor (`travel`) | 137 | 411 | 11 |
| Yrken (`occupations`) | 108 | 324 | 13 |
| Hem, skola och kläder (`home-school-clothes`) | 211 | 633 | 20 |
| Mellan kategorier | — | — | 0 |
| **Totalt** | 2439 | 7317 | 304 |

På nivån Välkända finns **525** begrepp, på Mellannivå **1568** och på Expert **346**.

Med standardnivån `familiar` och alla kategorier valda finns 525 begrepp och 70 par.

## Automatisk validering

Valideringen kontrollerar JSON, obligatoriska fält, unika identifierare, namn, parreferenser och att varje ledtråd består av ett ord. Övriga kontroller av ledtrådstext hittar mönster att gå igenom manuellt.

- Strukturella fel **0**
- Dublett- och aliashändelser **0**
- Saknade obligatoriska fält **0**
- Ledtrådar som återkommer för minst 3 begrepp i samma kategori på samma ledtrådsnivå **30**
- Träffar på generiska ledtrådar **0**
- Ledtrådar med ordet eller ett angivet alias **0**

### Återanvända ledtrådar

| Kategori | Ledtrådsnivå | Normaliserad ledtråd | Antal begrepp | Ord-ID |
| --- | --- | --- | ---: | --- |
| animals | hard | nattaktiv | 4 | animals-aye-aye, animals-badger, animals-hamster, animals-skunk |
| animals | normal | flock | 4 | animals-american-bison, animals-baboon, animals-grey-wolf, animals-sheep |
| animals | normal | öken | 4 | animals-dromedary, animals-fennec, animals-gerbil, animals-rattlesnake |
| clash-royale | hard | försvar | 4 | clash-royale-barbarian-barrel, clash-royale-goblin-hut, clash-royale-knight, clash-royale-tower-princess |
| clash-royale | hard | svärm | 4 | clash-royale-baby-dragon, clash-royale-fireball, clash-royale-mother-witch, clash-royale-skeleton-king |
| clash-royale | normal | knuff | 4 | clash-royale-bowler, clash-royale-fireball, clash-royale-giant-snowball, clash-royale-monk |
| animals | easy | taggar | 3 | animals-echidna, animals-hedgehog, animals-sea-urchin |
| animals | hard | asätare | 3 | animals-tasmanian-devil, animals-virginia-opossum, animals-wolverine |
| animals | hard | bakhåll | 3 | animals-nile-crocodile, animals-pike, animals-reticulated-python |
| animals | hard | nyfiken | 3 | animals-capuchin, animals-kea, animals-pet-rat |
| animals | hard | savann | 3 | animals-blue-wildebeest, animals-impala, animals-ostrich |
| animals | normal | gift | 3 | animals-adder, animals-black-widow, animals-king-cobra |
| animals | normal | surr | 3 | animals-bumblebee, animals-housefly, animals-mosquito |
| clash-royale | hard | avbrott | 3 | clash-royale-electro-spirit, clash-royale-inferno-tower, clash-royale-lightning |
| clash-royale | hard | avstånd | 3 | clash-royale-bandit, clash-royale-electro-giant, clash-royale-mega-knight |
| clash-royale | hard | kungstorn | 3 | clash-royale-firecracker, clash-royale-fisherman, clash-royale-tornado |
| clash-royale | hard | motanfall | 3 | clash-royale-elite-barbarians, clash-royale-goblin-cage, clash-royale-minions |
| clash-royale | hard | överraskning | 3 | clash-royale-freeze, clash-royale-goblin-drill, clash-royale-miner |
| clash-royale | normal | delning | 3 | clash-royale-elixir-golem, clash-royale-golem, clash-royale-royal-hogs |
| clash-royale | normal | laddning | 3 | clash-royale-inferno-dragon, clash-royale-inferno-tower, clash-royale-sparky |
| food | easy | orange | 3 | food-carrot, food-cheese-puffs, food-sweet-potato |
| food | hard | fyllning | 3 | food-black-beans, food-pita, food-tacos |
| food | hard | syrlig | 3 | food-kefir, food-key-lime-pie, food-passion-fruit |
| food | normal | baljväxt | 3 | food-black-beans, food-chickpeas, food-roasted-peanuts |
| food | normal | fyllning | 3 | food-omelette, food-profiteroles, food-spring-roll |
| food | normal | grön | 3 | food-broccoli, food-kiwi, food-pear |
| food | normal | kryddor | 3 | food-biryani, food-gingerbread-cookie, food-glogg |
| food | normal | lager | 3 | food-lasagna, food-moussaka, food-trifle |
| food | normal | nötter | 3 | food-baklava, food-peanut-brittle, food-trail-mix |
| food | normal | tortilla | 3 | food-enchiladas, food-quesadilla, food-tacos |

## Redaktionell granskning

Källfilerna markerar **2439** begrepp som redaktionellt genomgångna och **0** som osäkra.

Redaktören bedömer om ord och ledtrådar är naturliga på svenska, om närliggande ord representerar samma begrepp och om paren är jämförbara och går att skilja åt. Bedöm även ledtrådens styrka i små underkategorier.
