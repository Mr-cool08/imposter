# Gränssnittet

`app/templates/index.html` laddar ett gemensamt skal och de svenska gränssnittstexterna från `/api/i18n/sv.json`. `ui.mjs` öppnar `mountLocal(ctx)` direkt på `/` och visar en sparad omgång eller spelinställningarna. Egna ordpaket går att redigera via Appval mellan omgångar.

## Spelvyn

1. `mountSettings(ctx, {root, settings, playerCount, onChange, onSelection})` visar läge, ordmaterial och val av roller. `getSelection()` ger `{words, pairs, issues, loading, error}`. Första rollkortet öppnas först när spelarna och urvalet har validerats.
2. Lokalvyn ber en spelare i taget att ta över mobilen. Spelaren trycker för att visa kortet och döljer det innan nästa spelare tar över. Fokusförlust, bakgrundsläge och återställning från webbläsarens snabbcache döljer kortet.
3. Efter sista kortet visas vem som ger första ledtråden. Efter diskussionen kan gruppen välja **Starta omröstning** eller **Visa roller**. Det senare valet öppnar en bekräftelse inför avslöjandet.
4. Vid omröstning öppnar varje spelare sin egen röstvy och bekräftar ett val innan mobilen lämnas vidare. En öppen röstvy döljs när spelaren lämnar sidan eller tappar fokus. Då får samma spelare öppna vyn igen och göra sitt val på nytt.
5. Efter sista rösten visas de samlade röstetalen, eventuell delad förstaplats och omgångens vinnare. Båda vägarna till avslöjandet visar ord, roller och faktiskt spelläge och ger val att spela igen eller återgå till inställningarna.

I spellägen som kan dela ut ledtrådar finns inställningen **Ledtrådens styrka** med valet **Ingen ledtråd**. I Chaos visas inställningen när någon av profilerna kan dela ut ledtrådar.

## Spelregler

Skalet visar `/#regler` i `#guide-view` och anropar `mountGuide(ctx)` från `app/static/js/guide.mjs` med `ctx.root` satt till `#guide-content`. Guiden skapar rubriker och innehåll där med `ctx.t`, `ctx.el`, `ctx.modeName` och `ctx.roleName`.

Länken i sidhuvudet och länkarna tillbaka använder samma dokument. Hashen fungerar även vid direktstart och webbläsarens bakåt- och framåtnavigering. Lokalvyn döljer privata kort när den lämnas och behåller spelarnas plats i omgången.

## Random Imposters

Minsta och högsta antal imposters kan väljas från 0 till antalet tillagda spelare. Tomma gränser använder det tillåtna spannet automatiskt. Om båda gränserna är lika blir antalet fast. Joker och extra roller kan minska spannet.

Utfallet kan vara ingen imposter, Reverse med en ordkunnig spelare eller att alla är imposters. Det dragna utfallet visas vid avslöjandet. Random Imposters kan även användas som en profil i Chaos.

Tidigare sparade speciallägen flyttas till Random Imposters med motsvarande fast antal. För gamla val av Reverse och alla imposters följer antalet spelarlistan fram till att en gräns redigeras.

## Delade funktioner

- `ctx.t(key, values)` hämtar svensk text. `ctx.modeName(id)` och `ctx.roleName(id)` visar läges- och rollnamn.
- `ctx.el` skapar DOM-element med textnoder. `ctx.button` skapar knappar med gemensam stil och `ctx.notify` visar status och fel.
- `ctx.storage` sparar namn och mindre inställningar som JSON i `localStorage`. En minneskopia används om lagring blockeras.
- Lokalvyn sparar den pågående omgången i `sessionStorage` efter varje bekräftat steg. Vid omladdning i samma flik visas privata kort och röstvyer först när spelaren öppnar dem igen. Den sparade omgången rensas vid avslöjande eller avbrott. Om den inte går att läsa öppnas spelinställningarna.
- `mountExtras(ctx)` öppnar ordpaketsredigeraren. När redigeraren stängs uppdateras urvalet med `imposter:custom-content`.
