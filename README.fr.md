<div align="center">

<img src="docs/logo.png" alt="Logo de Thor Mirror" width="128">

# Thor Mirror

**Affiche et contrôle ta console Android depuis ton PC, en USB ou en Wi-Fi, avec le son.<br>Conçu pour l'AYN Thor, ses deux écrans compris.**

[Télécharger](#télécharger) · [Fonctions](#fonctions) · [Utilisation](#utilisation) · [Problèmes](#problèmes-fréquents) · [English](README.md)

</div>

---

Câble branché : l'image passe par l'**USB**, pour la meilleure qualité. Câble débranché : quelques secondes plus tard, elle revient en **Wi-Fi**, toute seule. Rebranché : retour en USB.

Thor Mirror est une petite application Windows avec son propre menu. Elle affiche l'écran principal, l'écran du bas, ou **les deux à la fois, disposés comme sur l'AYN Thor**. Elle peut faire sortir le son de la console sur le PC et te laisse utiliser la souris et le clavier du PC sur la console. Rien n'est installé sur la console.

> [!NOTE]
> **Surtout testé sur l'AYN Thor** (Snapdragon 8 Gen 2, Android 13). Les autres consoles Android devraient marcher mais n'ont pas encore été testées : [raconte-nous](../../issues/new/choose).

> [!IMPORTANT]
> **Première fois ?** Active d'abord le **débogage USB** sur la console, sinon Thor Mirror ne trouve rien : [guide étape par étape](#avant-de-commencer--activer-le-débogage-usb-une-seule-fois).

<p align="center">
  <img src="docs/screenshots/fr/home.png" width="32%" alt="Le menu">
  <img src="docs/screenshots/fr/thor-view.png" width="32%" alt="Les deux écrans en vue Thor">
  <img src="docs/screenshots/fr/wireless.png" width="32%" alt="Connexion sans câble avec le code à 6 chiffres">
</p>
<p align="center"><sub>Le menu · Les deux écrans en vue Thor (image de démo inventée) · Connexion sans câble</sub></p>

## Fonctions

| | |
|---|---|
| 🔌 **USB d'abord, Wi-Fi quand on débranche** | Bascule toute seule en quelques secondes, dans les deux sens. Le Wi-Fi se configure pendant que le câble est branché. |
| 🖥️ **Écran principal, du bas ou les deux** | Les deux écrans comme sur la console : celui du bas centré sous celui du haut. Ou côte à côte. |
| 🎮 **Vue Thor** | Toute la console sur ton PC : ses boutons s'allument et ses sticks bougent quand tu joues. Idéal pour les vidéos et les streams. |
| 🔊 **Le son où tu veux** | Sur la console, sur le PC (la console se tait), ou les deux. |
| 🖱️ **Contrôle depuis le PC** | Souris = toucher l'écran, clic droit = Retour, clic molette = Accueil, clavier = touches. |
| 📋 **Presse-papiers partagé** | `Ctrl+V` colle le texte du PC sur la console ; ce que tu copies sur la console arrive dans le presse-papiers du PC. |
| 🎚️ **Qualité au choix** | *Smooth*, *Balanced*, *Quality*, *Max*, à tout moment. Un petit indicateur dans le coin affiche USB / Wi-Fi, la qualité et les images par seconde. |
| 🌙 **Écran de la console sombre ou éteint** | En option : *Dark* (rétroéclairage au minimum, les boutons de la console marchent) ou *Off* (écrans éteints, contrôle depuis le PC). Tout revient à la fin. |
| 🧊 **60 Hz ou 120 Hz** | La console tourne à 60 Hz pendant le miroir (par défaut) et chauffe beaucoup moins, ou à 120 Hz pour l'image la plus fluide. Modifiable à tout moment ; son réglage revient à la fin. |
| 📸 **Captures et vidéos** | `F9` enregistre une capture à la taille réelle de l'écran, `F10` démarre / arrête une vidéo (.mp4 avec le son de la console, image en qualité d'origine, presque sans effort en plus). Dans `Vidéos\Thor Mirror`. |
| 🎮 **Applis et clavier-manette** | `F8` affiche les jeux et applis de la console (avec leurs icônes) et en ouvre un sur l'écran du haut ou du bas. `F6` transforme le clavier en manette (stick ZQSD/WASD, flèches = croix...), chaque touche se change. |
| 📁 **Transfert de fichiers** | `F12` (ou *Fichiers* dans la barre) : envoyer des fichiers du PC vers la console (sélecteur de fichiers de Windows, dans *Download* ou le dossier ouvert), parcourir les dossiers de la console (mémoire interne, carte SD) et copier des fichiers ou des dossiers entiers sur le PC, avec une barre de progression. |
| ⬆️ **Mises à jour intégrées** | Quand une nouvelle version sort, *Mettre à jour* la télécharge, la vérifie et l'installe, puis Thor Mirror se rouvre. Tes réglages restent. |
| 🌍 **Anglais ou français** | Choisis la langue en haut du menu. |
| 🎨 **Code couleur** | Vert = USB / frais / bon, bleu = Wi-Fi, doré = en cours ou ton choix, rouge = problème. |
| 🪟 **Application simple** | Un menu court (les réglages moins courants sont rangés sous *Plus de réglages*, l'aide s'affiche quand la souris reste sur un choix), puis des boutons sur l'image quand tu bouges la souris. Tes choix sont mémorisés. |

<p align="center">
  <img src="docs/thor-view.png" width="420" alt="Vue Thor : toute la console, avec les boutons appuyés allumés">
  <br><em>Vue Thor (illustration avec des appuis simulés)</em>
</p>

## Avant de commencer : activer le débogage USB (une seule fois)

> [!IMPORTANT]
> Thor Mirror parle à la console grâce au **débogage USB** d'Android. Il est **désactivé** sur une console neuve, et Android le cache : sans lui, Thor Mirror affiche **No console found** (aucune console trouvée). Fais ces étapes une seule fois, ça prend 2 minutes. Les noms des menus sont en français et, entre parenthèses, en anglais (si ta console est en anglais).

**Étape 1 : devenir développeur**
1. Sur la console, ouvre **Paramètres** (*Settings*).
2. Descends tout en bas et touche **À propos de l'appareil** (*About device*). Sur certains appareils, ça s'appelle *À propos du téléphone* ou *À propos de la tablette*.
3. Trouve **Numéro de build** (*Build number*). Il est souvent tout en bas de la page, parfois dans *Informations sur le logiciel*.
4. Touche **7 fois de suite** sur **Numéro de build**. Après quelques appuis, la console compte (« Plus que 3 étapes pour devenir développeur »).
5. Tape le code ou le schéma de la console s'il est demandé.
6. Le message **« Vous êtes maintenant développeur ! »** (*You are now a developer!*) s'affiche. S'il dit « Inutile, vous êtes déjà développeur », c'est bon aussi.

**Étape 2 : activer le débogage USB**
1. Reviens dans **Paramètres** › **Système** (*System*) › **Options pour les développeurs** (*Developer options*). Tu ne trouves pas ? Tape `développeur` dans la barre de recherche en haut des Paramètres.
2. Vérifie que l'interrupteur tout en haut, **Utiliser les options pour les développeurs** (*Use developer options*), est **activé**.
3. Descends jusqu'à la partie *Débogage* (*Debugging*) et active **Débogage USB** (*USB debugging*).
4. Touche **OK** sur l'avertissement.

**Étape 3 : brancher la console**
1. Branche la console au PC avec un câble USB **de données**. Beaucoup de câbles ne font que charger : si rien ne se passe à l'étape 4, essaie un autre câble.
2. Branche-la directement sur le PC (pas sur un hub, ni sur un port de façade qui bouge).
3. Si la console affiche une notification ou une fenêtre **« Utiliser la connexion USB pour »** (*Use USB for*), choisis **Transfert de fichiers** (*File transfer*). En *Recharge uniquement*, certaines consoles cachent la fenêtre suivante.

**Étape 4 : autoriser le PC**
1. Ouvre Thor Mirror sur le PC.
2. Sur l'écran de la console, la fenêtre **« Autoriser le débogage USB ? »** (*Allow USB debugging?*) apparaît. Le menu de Thor Mirror affiche *Allow USB debugging on the console* pendant qu'il attend.
3. Coche **Toujours autoriser sur cet ordinateur** (*Always allow from this computer*), puis touche **Autoriser** (*Allow*).
4. Le menu de Thor Mirror affiche maintenant **Connected by USB** : c'est prêt, clique sur **Start**.

Pour le Wi-Fi sans câble ensuite, voir *Pas de câble ?* plus bas (il faut le *Débogage sans fil* (*Wireless debugging*), dans les mêmes *Options pour les développeurs*).

**Toujours « No console found » ?**
- Pas de fenêtre « Autoriser le débogage USB ? » ? Débranche et rebranche le câble, et vérifie que la console est déverrouillée (écran allumé).
- Dans les *Options pour les développeurs*, touche **Révoquer les autorisations de débogage USB** (*Revoke USB debugging authorizations*), puis débranche et rebranche : la fenêtre revient.
- Désactive puis réactive le *Débogage USB*.
- Essaie un autre câble ou un autre port USB (un câble de données, pas seulement de charge).
- Ferme les autres outils qui utilisent adb (Android Studio, scrcpy, d'autres applis de miroir) et relance Thor Mirror.
- Toujours bloqué ? Clique sur **Report a bug** dans le menu et joins `thor_mirror.log`.

## Télécharger

1. Va dans [**Releases**](../../releases) et télécharge **`ThorMirror-Setup-v….exe`**.
2. Lance-le : Thor Mirror s'installe pour ton compte (sans droits administrateur), avec un **raccourci sur le bureau** et une entrée dans le menu Démarrer. Tout est dedans : ni Python ni adb à installer. Pour mettre à jour, lance le nouvel installateur : tes réglages sont gardés.

**Pas de câble ?** Sur Android 11+, clique sur **Sans câble** dans le menu, active le *Débogage sans fil* sur la console (même Wi-Fi que le PC), touche *Associer l'appareil avec un code d'association* et tape le code à 6 chiffres dans Thor Mirror (pas besoin de caméra ; un code QR existe aussi pour les appareils qui en ont une). Le code n'est demandé qu'une seule fois (sécurité d'Android). Ensuite, tant que le *Débogage sans fil* est actif, Thor Mirror trouve la console tout seul sur le Wi-Fi (« AYN Thor found on Wi-Fi ») et s'y connecte sans câble ni code, même si son port a changé. Si l'adresse de la console a aussi changé (nouvelle adresse donnée par la box), Thor Mirror la cherche sur le réseau et la reconnaît grâce à son numéro de série.

Tu préfères sans installation ? Prends **`ThorMirror-…-windows.zip`** et décompresse-le où tu veux.

Thor Mirror te prévient dans son menu quand une nouvelle version sort sur GitHub.

> [!TIP]
> **« Windows a protégé votre ordinateur » ?** Thor Mirror n'est pas signé (un certificat est payant). Clique sur **Informations complémentaires** › **Exécuter quand même**. Tout le code source est dans ce dépôt.

## Utilisation

### La première fois

1. Sur la console, active le **débogage USB** (voir [Avant de commencer](#avant-de-commencer--activer-le-débogage-usb-une-seule-fois)).
2. Branche la console au PC avec un **câble USB de données**.
3. Double-clique sur **`ThorMirror.exe`** et accepte la demande sur la console.
4. Dans le menu, choisis l'**écran**, la **qualité**, le **son** et le **contrôle**, puis clique sur **Start**.

### Pendant le miroir

- **Bouge la souris** pour afficher les boutons : Menu, Écran, Qualité, Disposition, Son, Contrôle, Écran de la console éteint, Plein écran, Info.
- Les changements de mode glissent en place, et la dernière image reste affichée pendant le redémarrage de la capture (toutes les 3 minutes) ou la bascule USB / Wi-Fi.
- **Écran de la console** (menu ou barre du haut, `O`) : *Dark* met le rétroéclairage au minimum, les boutons et le tactile de la console continuent de marcher. *Off* éteint les écrans : sur l'AYN Thor ses boutons et son tactile s'endorment aussi, contrôle-la depuis le PC. Dans les deux cas l'image arrive sur le PC, et tout revient quand tu reviens au menu, fermes Thor Mirror ou changes l'option. Si Thor Mirror est tué, tout revient au démarrage suivant, ou appuie deux fois sur le bouton power.
- **Fréquence de la console** (menu, barre du haut ou `R`) : *60 Hz* (par défaut, chauffe moins) ou *120 Hz* (le plus fluide).
- Un problème ? **Signaler un bug** dans le menu ouvre la page des issues GitHub ; joins `thor_mirror.log`.
- **Débranche le câble** quand tu veux : l'image revient en Wi-Fi (PC et console sur le même réseau).
- **`Échap`** revient au menu.

### Touches

| Touche | Action |
|---|---|
| `F9` | Capture d'écran (dans `Vidéos\Thor Mirror`) |
| `F10` | Démarrer / arrêter une vidéo (avec le son) |
| `F8` | Applis de la console : ouvrir un jeu |
| `F12` | Fichiers : envoyer des fichiers sur la console, en récupérer |
| `F6` | Clavier comme manette, oui / non |
| `F11` / double-clic | Plein écran |
| `Échap` | Quitter le plein écran, revenir au menu, ou fermer |
| `B` | Écran principal › écran du bas › les deux |
| `L` | Les deux écrans : superposés › côte à côte › vue Thor |
| `Q` · `1`–`4` | Qualité : suivante · Smooth / Balanced / Quality / Max |
| `F` | Info dans le coin : USB / Wi-Fi, qualité, images par seconde |
| `O` | Écran de la console : allumé › sombre › éteint (contrôle désactivé) |
| `R` | Console à 60 Hz › 120 Hz (contrôle désactivé) |
| `F7` / `T` | Vue Thor : régler les boutons de la console (`T` seulement contrôle désactivé) |
| `H` / `F1` | Aide |

Avec le **contrôle activé**, le clavier va à la console, sauf `F6`, `F7`, `F8`, `F9`, `F10`, `F11`, `F12` et `Échap`. `Ctrl+V` colle le presse-papiers du PC sur la console.

### Touches de la manette

En mode *Clavier : manette* (`F6`), n'importe quelle touche du PC peut appuyer sur n'importe quel bouton de la console. Ouvre **More settings › Gamepad keys...**, clique sur un bouton (A, L1, Start, stick gauche haut...), puis appuie sur la touche voulue. Une touche déjà prise par un autre bouton échange sa place avec lui. **Set them all** demande tous les boutons à la suite, **Reset** remet les touches par défaut. Les touches sont gardées dans `settings.json` sur chaque PC : un ami règle ses propres touches sur son PC. `F6`–`F12` et `Échap` restent à Thor Mirror.

### Fichiers

**`F12`** (ou **Fichiers** dans la barre, pendant le miroir) ouvre le panneau des fichiers :

- **Envoyer des fichiers sur la console** : choisis un ou plusieurs fichiers sur le PC (sélecteur de fichiers de Windows). Ils vont dans le dossier affiché dans le panneau : *Download* (`/sdcard/Download`) au début, ou le dossier que tu as ouvert, par exemple le dossier des ROM d'un émulateur sur la carte SD.
- **Récupérer des fichiers de la console** : ouvre un dossier (*Download*, *Mémoire interne*, *Carte SD*), puis clique sur un fichier, ou sur la flèche à droite d'un fichier ou d'un dossier, pour le copier sur le PC dans `Téléchargements\Thor Mirror` (*Dossier du PC* l'ouvre).
- Chaque transfert a une barre de progression et sa vitesse, et peut être arrêté (✕). Ils passent l'un après l'autre, continuent quand le panneau est fermé (le bouton *Fichiers* affiche le %), et un fichier qui existe déjà n'est jamais écrasé : le nouveau reçoit ` (2)` dans son nom.
- Les fichiers passent par le protocole de transfert d'adb (celui de `adb push` / `adb pull`), en USB ou en Wi-Fi. Pas de glisser-déposer.

### Presse-papiers

- **Copier-coller** (il faut le *contrôle activé*) : `Ctrl+V` dans la fenêtre colle le texte du PC sur la console. Le texte que tu copies sur la console arrive tout seul dans le presse-papiers du PC.

### Son

| Choix | Effet | Il faut |
|---|---|---|
| Console | Le son reste sur la console | — |
| PC | Le son sort du PC, la console se tait | Android 11+ |
| Both | Le son sort du PC et de la console | Android 13+ |

Certaines applis interdisent la capture de leur son : elles restent muettes sur le PC.

## Problèmes fréquents

> [!IMPORTANT]
> **Windows Defender supprime `ThorMirror.exe`** (par exemple `Behavior:Win32/DefenseEvasion.A!ml`) ? C'est une fausse alerte : Thor Mirror n'est pas encore signé, et il lance adb en arrière-plan et envoie des commandes à ta console, ce que la détection par comportement de Defender peut prendre pour un logiciel malveillant. Tout le code est dans ce dépôt et le paquet est fabriqué par GitHub Actions à partir de lui.
> 1. *Sécurité Windows › Protection contre les virus et menaces › Gérer les paramètres › Exclusions › Ajouter une exclusion › Dossier*, puis choisis le dossier de Thor Mirror.
> 2. *Historique de protection* › l'alerte › *Actions › Restaurer*.
>
> Signaler le fichier à Microsoft aide à retirer l'alerte pour tout le monde : [envoyer le fichier](https://www.microsoft.com/wdsi/filesubmission). `SHA256SUMS.txt` dans le zip permet de vérifier que tes fichiers sont bien ceux fabriqués par GitHub.
>
> Seul un certificat de signature de code fait disparaître pour de bon l'écran bleu « Windows a protégé votre ordinateur » ; Thor Mirror n'en a pas encore.

| Problème | Essaie |
|---|---|
| « No console found » / « Device not found » | Active le débogage USB et accepte la demande sur la console : voir [Avant de commencer](#avant-de-commencer--activer-le-débogage-usb-une-seule-fois). Utilise un câble **de données**. |
| Rien en Wi-Fi | Après un redémarrage de la console, branche-la une fois en USB. Vérifie que les deux sont sur le même réseau. |
| Image saccadée | Choisis *Smooth* ou *Balanced* et passe en USB. L'indicateur (`F`) affiche les images par seconde (peu sur un écran immobile : c'est normal). |
| Pas de son sur le PC | Vérifie que `thor-mirror-server.jar` est à côté de `ThorMirror.exe`. Certaines applis bloquent la capture. |
| Fenêtre trop grande ou floue | Supprime `settings.json` à côté de l'application. |
| Autre chose | Ouvre une [issue](../../issues/new/choose) avec le fichier `thor_mirror.log` (à côté de l'application). |

### Vue Thor

Avec **Both screens**, choisis la disposition **Thor view + buttons**. Thor Mirror dessine la console comme l'AYN Thor et lit ses boutons en direct avec l'outil `getevent` d'Android (rien à installer en plus) : X/Y/A/B dans leurs couleurs, la croix, les deux sticks avec leurs anneaux lumineux, L1/R1 devant et L2/R2 derrière, Select / Start aux coins hauts de l'écran du bas, Home / Back à ses coins bas et le bouton AYN en bas au milieu. Les boutons appuyés s'allument avec une onde, les sticks bougent et les gâchettes analogiques se remplissent. Ça marche en USB et en Wi-Fi.

**Set up buttons :** si un bouton s'allume au mauvais endroit ou pas du tout (un autre firmware ou une autre console peut envoyer d'autres codes), choisis **Set up buttons** dans la barre du haut (liste *Both screens* ou *More*) ou appuie sur `F7` puis appuie sur chaque bouton quand il est entouré en doré : Home, Back, le bouton AYN, Select, Start, puis A, B, X, Y, L1, R1, L3 et R3. Thor Mirror s'en souvient (`Espace` passe un bouton, `Retour arrière` remet les boutons par défaut, `Échap` annule). La croix, les sticks et L2 / R2 sont lus sur les axes de la manette et n'ont pas besoin de réglage.

**Manette de la console : mode Xbox / mode standard :** la manette de l'AYN Thor a deux modes dans ses propres réglages. Thor Mirror attend le *mode Xbox*. Si la console est en mode *Standard*, A et B (et X et Y) s'allument inversés : choisis **Standard mode** dans la liste *More* de la barre du haut. Le clavier-manette suit le même choix.

Si un bouton de ta console ne s'allume pas, son nom est écrit dans `thor_mirror.log` : ouvre une issue avec, et il sera ajouté.

## Limites (version 0.11)

- L'image vient de l'enregistreur intégré à Android : il redémarre toutes les 3 minutes (l'enregistrement suivant démarre juste avant, l'image continue) et la latence est un peu plus élevée que des outils dédiés. *Prévu : l'image par le programme de Thor Mirror sur la console.*
- Contrôle : un doigt (pas encore de pincement), touches du clavier, clavier comme manette (F6) ; une vraie manette branchée au PC n'est pas encore gérée.
- Vidéos (`F10`) : avec les deux écrans, une vidéo par écran. Le son a besoin de la capture de lecture d'Android 13 (comme *Son : PC*).
- Fichiers (`F12`) : seulement le stockage partagé (mémoire interne, carte SD), comme un gestionnaire de fichiers ; les fichiers cachés ne sont pas affichés ; rien n'est supprimé sur la console depuis le PC.
- La mise à jour intégrée a besoin que le dépôt GitHub soit public, et marche avec la version installée (la version zip ouvre la page de téléchargement).

Le [journal des versions](CHANGELOG.md) détaille les changements.

## Crédits

- Écrit par **Akizek**. Développé avec l'aide de l'IA (Claude).
- Une partie du programme de la console (`FakeContext.java`, `AudioCapture.java` : la capture du son ; dans `Power.java`, l'extinction des écrans ; dans `Apps.java`, le contexte d'application pour les icônes) est adaptée de [scrcpy](https://github.com/Genymobile/scrcpy) de Genymobile et Romain Vimont, sous licence Apache 2.0 — voir [`licenses/scrcpy-Apache-2.0.txt`](licenses/scrcpy-Apache-2.0.txt). Tout le reste est le code de Thor Mirror.
- Utilise PyAV, pygame, NumPy, python-sounddevice et **adb** de Google. Le paquet Windows inclut leurs licences.

Projet indépendant, sans lien avec AYN, Google ou le projet scrcpy.

## Soutenir

Thor Mirror est gratuit. S'il vous est utile, vous pouvez soutenir son développement sur [Ko-fi](https://ko-fi.com/akizek) ☕

## Licence

[MIT](LICENSE) © Akizek
