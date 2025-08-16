import discord
from discord.ext import commands
import logging
import asyncio
import re
from typing import Optional
import json
import os
from datetime import datetime, timedelta
from database import mod_db
import difflib
import random
import operator

logger = logging.getLogger(__name__)

# In-memory pet database
PET_DATABASE = {}
PET_DATA_FILE = "pet_values.json"

# Load existing pet data on startup
def load_pet_data():
    global PET_DATABASE
    try:
        if os.path.exists(PET_DATA_FILE):
            with open(PET_DATA_FILE, 'r') as f:
                PET_DATABASE = json.load(f)
            logger.info(f"Loaded {len(PET_DATABASE)} pets from database")
        else:
            PET_DATABASE = {}
            logger.info("No existing pet database found, starting fresh")
    except Exception as e:
        logger.error(f"Error loading pet data: {e}")
        PET_DATABASE = {}

# Save pet data to file
def save_pet_data():
    try:
        with open(PET_DATA_FILE, 'w') as f:
            json.dump(PET_DATABASE, f, indent=2)
        logger.info(f"Saved {len(PET_DATABASE)} pets to database")
    except Exception as e:
        logger.error(f"Error saving pet data: {e}")

# Enhanced pet name detection patterns - Updated for your exact format
PET_PATTERNS = [
    # Primary pattern for your exact format: "Capybara-650T┆ Demand: High┆Image:https://..."
    r'([A-Za-z\s]+?)\s*-\s*([^┆\n]+?)┆\s*Demand:\s*([^┆\n]+?)┆\s*Image:\s*(https?://[^\s\n]+)',
    # Fallback patterns for other formats
    r'([A-Za-z\s]+?)\s*-\s*([^┆\n]+?)┆\s*Demand:\s*([^┆\n]+)',
    r'Pet-\s*([^┆\n]+).*?Value┆\s*([^┆\n]+).*?Demand:\s*([^┆\n]+)',
    r'([A-Za-z\s]+)\s*-\s*Value:\s*([^,\n]+),?\s*Demand:\s*([^\n]+)',
    r'([A-Za-z\s]+)\s*┆\s*([^┆\n]+)\s*┆\s*([^┆\n]+)',
    r'🐾\s*([A-Za-z\s]+)\s*.*?Value:\s*([^,\n]+).*?Demand:\s*([^\n]+)',
    r'([A-Za-z\s]+)\s*-\s*([0-9.]+[KMBTQqi]*)\s*┆\s*Demand:\s*([^┆\n]+)',
    r'•\s*([A-Za-z\s]+)\s*-\s*([0-9.]+[KMBTQqi]*)\s*🪙',
]

def get_similarity_score(name1, name2):
    """Enhanced similarity scoring with fuzzy matching"""
    name1 = name1.lower().strip()
    name2 = name2.lower().strip()

    # Exact match
    if name1 == name2:
        return 100

    # Check if search term is contained in pet name
    if name1 in name2 or name2 in name1:
        return 95

    # Check word overlap
    words1 = set(name1.split())
    words2 = set(name2.split())
    common_words = words1.intersection(words2)

    if common_words:
        overlap_ratio = len(common_words) / max(len(words1), len(words2))
        if overlap_ratio >= 0.4:
            return int(overlap_ratio * 85)

    # Fuzzy string matching
    from difflib import SequenceMatcher
    ratio = SequenceMatcher(None, name1, name2).ratio()
    if ratio >= 0.6:
        return int(ratio * 80)

    # Partial matches
    if any(word in name2 for word in words1 if len(word) > 2):
        return 60

    return 0

def find_best_pet_matches(search_name, max_results=5):
    """Find best matching pets with improved scoring"""
    matches = []

    for key, pet_data in PET_DATABASE.items():
        score = get_similarity_score(search_name, pet_data['name'])
        if score > 40:  # Lower threshold for better results
            matches.append((pet_data, score))

    # Sort by similarity score (highest first)
    matches.sort(key=lambda x: x[1], reverse=True)
    return matches[:max_results]

async def process_pet_value_message(message, provided_image_url=None):
    """Enhanced pet value processing with instant updates and proper image extraction"""
    content = message.content

    # Skip messages from games like Wordbomb, Trivia, etc.
    if any(game_word in content.lower() for game_word in [
        'wordbomb', 'trivia', 'akinator', 'pokemon', 'countryball', 'higher lower',
        'word chain', 'rhyme time', 'scramble', 'hangman', 'twenty questions',
        'truth or dare', 'never have i ever', 'would you rather', 'counting',
        'rock paper scissors', 'tic tac toe', 'connect 4', 'chess', 'checkers'
    ]):
        logger.info(f"Skipping game message: {content[:50]}...")
        return

    # Skip messages that are just random words without pet context
    if not any(keyword in content.lower() for keyword in [
        'value', 'demand', 'pet', '🐾', '🪙', 'high', 'medium', 'low', 'extremely', 'image:', '┆'
    ]):
        return

    # Collect all images from the message
    image_urls = []

    if message.attachments:
        for attachment in message.attachments:
            if attachment.content_type and attachment.content_type.startswith('image/'):
                image_url = attachment.url
                image_urls.append(image_url)
                logger.info(f"Found attachment image: {attachment.filename}")

    if message.embeds:
        for embed in message.embeds:
            if embed.image and embed.image.url:
                image_url = embed.image.url
                image_urls.append(image_url)
            elif embed.thumbnail and embed.thumbnail.url:
                image_url = embed.thumbnail.url
                image_urls.append(image_url)

    if provided_image_url:
        image_urls.append(provided_image_url)

    # Enhanced pattern matching with image extraction
    found_pets = []
    for pattern in PET_PATTERNS:
        matches = re.findall(pattern, content, re.IGNORECASE | re.MULTILINE)
        for match in matches:
            if len(match) >= 3:
                pet_name = match[0].strip()
                value = match[1].strip()
                demand = match[2].strip()

                # Check if this pattern includes image URL (4th group)
                extracted_image_url = None
                if len(match) >= 4 and match[3]:
                    extracted_image_url = match[3].strip()
                    logger.info(f"Extracted image URL from text: {extracted_image_url[:50]}...")

                # Clean pet name - remove "lossless" prefix if present
                original_name = pet_name
                pet_name = re.sub(r'^(lossless\s*)', '', pet_name, flags=re.IGNORECASE).strip()
                pet_name = re.sub(r'[^\w\s]', '', pet_name).strip()

                # Skip if cleaning removed everything or left only short/invalid names
                if (not pet_name or
                    pet_name.lower() in ['lossless', 'losless', 'loss', 'less'] or
                    len(pet_name) < 2):
                    logger.info(f"Skipping invalid pet name after cleaning: '{original_name}' -> '{pet_name}'")
                    continue

                if len(pet_name) >= 2:
                    found_pets.append((pet_name, value, demand, extracted_image_url))

    # Store pets with images - FIXED assignment logic
    for i, pet_data in enumerate(found_pets):
        pet_name, value, demand = pet_data[:3]
        extracted_image_url = pet_data[3] if len(pet_data) > 3 else None

        assigned_image = None

        # Priority 1: Image URL extracted from the message text (most accurate)
        if extracted_image_url:
            assigned_image = extracted_image_url
            logger.info(f"Using extracted image URL for {pet_name}: {assigned_image[:50]}...")
        # Priority 2: Only assign attachment images if there's exactly ONE pet and ONE image
        elif len(found_pets) == 1 and len(image_urls) == 1:
            assigned_image = image_urls[0]
            logger.info(f"Assigning single attachment image to {pet_name}: {assigned_image[:50]}...")
        # Skip image assignment for multi-pet messages to prevent wrong associations
        elif len(found_pets) > 1:
            logger.info(f"Skipping image assignment for {pet_name} - multiple pets in message")
        else:
            logger.info(f"No suitable image found for {pet_name}")

        pet_key = pet_name.lower().replace(' ', '_')

        # Store pet data with instant update
        PET_DATABASE[pet_key] = {
            'name': pet_name,
            'value': value,
            'demand': demand,
            'last_updated': message.created_at.isoformat(),
            'message_id': message.id,
            'image_url': assigned_image
        }

        logger.info(f"Updated pet: {pet_name} - Value: {value} - Demand: {demand} - Image: {'Yes' if assigned_image else 'No'}")

    # Save data immediately for instant updates
    if found_pets:
        save_pet_data()
        logger.info(f"INSTANT UPDATE: Processed {len(found_pets)} pets and saved to database")

# Pet weight formula
BASE_WEIGHTS = {
    1: 1.00, 2: 1.09, 3: 1.18, 4: 1.27, 5: 1.36, 6: 1.45, 7: 1.55, 8: 1.64, 9: 1.73, 10: 1.82,
    11: 1.91, 12: 2.00, 13: 2.09, 14: 2.18, 15: 2.27, 16: 2.36, 17: 2.45, 18: 2.55, 19: 2.64, 20: 2.73,
    21: 2.82, 22: 2.91, 23: 3.00, 24: 3.09, 25: 3.18, 26: 3.27, 27: 3.36, 28: 3.45, 29: 3.55, 30: 3.64,
    31: 3.73, 32: 3.82, 33: 3.91, 34: 4.00, 35: 4.09, 36: 4.18, 37: 4.27, 38: 4.36, 39: 4.45, 40: 4.55,
    41: 4.64, 42: 4.73, 43: 4.82, 44: 4.91, 45: 5.00, 46: 5.09, 47: 5.18, 48: 5.27, 49: 5.36, 50: 5.45,
    51: 5.55, 52: 5.64, 53: 5.73, 54: 5.82, 55: 5.91, 56: 6.00, 57: 6.09, 58: 6.18, 59: 6.27, 60: 6.36,
    61: 6.45, 62: 6.55, 63: 6.64, 64: 6.73, 65: 6.82, 66: 6.91, 67: 7.00, 68: 7.09, 69: 7.18, 70: 7.27,
    71: 7.36, 72: 7.45, 73: 7.55, 74: 7.64, 75: 7.73, 76: 7.82, 77: 7.91, 78: 8.00, 79: 8.09, 80: 8.18,
    81: 8.27, 82: 8.36, 83: 8.45, 84: 8.55, 85: 8.64, 86: 8.73, 87: 8.82, 88: 8.91, 89: 9.00, 90: 9.09,
    91: 9.18, 92: 9.27, 93: 9.36, 94: 9.45, 95: 9.55, 96: 9.64, 97: 9.73, 98: 9.82, 99: 9.91, 100: 10.00
}

intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix=['gs.', 'gs '], intents=intents)

# Channel IDs
TARGET_CHANNEL_ID = 1401169397850308708
PET_VALUES_CHANNEL_ID = 1391477739680301187
REPORT_CHANNEL_ID = 1403179951431094404
AUTOMOD_REPORT_CHANNEL_ID = 1405317544507609180

# Automod banned words
BANNED_WORDS = [
    'negr', 'gay', 'epstiened', 'fatass', 'dildo', 'vagina', '@everyone', 'nudes', 'epstein', 'diddy',
    'fetish', 'bitch ass', 'bitchass', 'doxx', 'chong', 'nigga', 'anal', 'asshole', 'boob', 'didy',
    'femboy', '𝗇𝗂𝗀𝗀𝖺', 'horny', 'whore', 'diddle', 'slut', 'sybau', 'lgbtq', 'drug', 'penis',
    'goon', 'dick', 'pussy', 'twerk', 'porn', 'niger', 'fag', 'lgbt', 'slag', 'blackie', 'sex',
    'prostitute', 'nigger', 'retard', 'diddled', 'niggas', 'dih', 'feet', 'staffappquestions'
]

# Country guessing game data
COUNTRIES_FLAGS = {
    "🇺🇸": "United States", "🇬🇧": "United Kingdom", "🇨🇦": "Canada", "🇦🇺": "Australia", "🇩🇪": "Germany",
    "🇫🇷": "France", "🇮🇹": "Italy", "🇪🇸": "Spain", "🇯🇵": "Japan", "🇰🇷": "South Korea", "🇨🇳": "China",
    "🇧🇷": "Brazil", "🇲🇽": "Mexico", "🇦🇷": "Argentina", "🇮🇳": "India", "🇷🇺": "Russia", "🇿🇦": "South Africa",
    "🇪🇬": "Egypt", "🇳🇬": "Nigeria", "🇰🇪": "Kenya", "🇸🇪": "Sweden", "🇳🇴": "Norway", "🇩🇰": "Denmark",
    "🇫🇮": "Finland", "🇳🇱": "Netherlands", "🇧🇪": "Belgium", "🇨🇭": "Switzerland", "🇦🇹": "Austria",
    "🇵🇱": "Poland", "🇨🇿": "Czech Republic", "🇭🇺": "Hungary", "🇬🇷": "Greece", "🇹🇷": "Turkey",
    "🇮🇪": "Ireland", "🇵🇹": "Portugal", "🇮🇸": "Iceland", "🇱🇺": "Luxembourg", "🇲🇹": "Malta",
    "🇨🇾": "Cyprus", "🇧🇬": "Bulgaria", "🇷🇴": "Romania", "🇭🇷": "Croatia", "🇸🇮": "Slovenia",
    "🇸🇰": "Slovakia", "🇪🇪": "Estonia", "🇱🇻": "Latvia", "🇱🇹": "Lithuania", "🇺🇦": "Ukraine",
    "🇧🇾": "Belarus", "🇲🇩": "Moldova", "🇷🇸": "Serbia", "🇧🇦": "Bosnia and Herzegovina", "🇲🇪": "Montenegro",
    "🇲🇰": "North Macedonia", "🇦🇱": "Albania", "🇽🇰": "Kosovo", "🇮🇱": "Israel", "🇯🇴": "Jordan",
    "🇱🇧": "Lebanon", "🇸🇾": "Syria", "🇮🇶": "Iraq", "🇮🇷": "Iran", "🇸🇦": "Saudi Arabia", "🇦🇪": "UAE",
    "🇰🇼": "Kuwait", "🇶🇦": "Qatar", "🇧🇭": "Bahrain", "🇴🇲": "Oman", "🇾🇪": "Yemen", "🇦🇫": "Afghanistan",
    "🇵🇰": "Pakistan", "🇧🇩": "Bangladesh", "🇱🇰": "Sri Lanka", "🇳🇵": "Nepal", "🇧🇹": "Bhutan",
    "🇲🇻": "Maldives", "🇹🇭": "Thailand", "🇻🇳": "Vietnam", "🇰🇭": "Cambodia", "🇱🇦": "Laos",
    "🇲🇾": "Malaysia", "🇸🇬": "Singapore", "🇮🇩": "Indonesia", "🇵🇭": "Philippines", "🇧🇳": "Brunei",
    "🇹🇱": "East Timor", "🇲🇳": "Mongolia", "🇰🇿": "Kazakhstan", "🇺🇿": "Uzbekistan", "🇰🇬": "Kyrgyzstan",
    "🇹🇯": "Tajikistan", "🇹🇲": "Turkmenistan", "🇬🇪": "Georgia", "🇦🇲": "Armenia", "🇦🇿": "Azerbaijan",
    "🇲🇦": "Morocco", "🇹🇳": "Tunisia", "🇩🇿": "Algeria", "🇱🇾": "Libya", "🇸🇩": "Sudan", "🇪🇭": "Western Sahara",
    "🇲🇷": "Mauritania", "🇲🇱": "Mali", "🇧🇫": "Burkina Faso", "🇳🇪": "Niger", "🇹🇩": "Chad",
    "🇸🇳": "Senegal", "🇬🇲": "Gambia", "🇬🇼": "Guinea-Bissau", "🇬🇳": "Guinea", "🇸🇱": "Sierra Leone",
    "🇱🇷": "Liberia", "🇨🇮": "Ivory Coast", "🇬🇭": "Ghana", "🇹🇬": "Togo", "🇧🇯": "Benin",
    "🇨🇲": "Cameroon", "🇨🇫": "Central African Republic", "🇹🇩": "Chad", "🇸🇸": "South Sudan",
    "🇪🇹": "Ethiopia", "🇪🇷": "Eritrea", "🇩🇯": "Djibouti", "🇸🇴": "Somalia", "🇺🇬": "Uganda",
    "🇷🇼": "Rwanda", "🇧🇮": "Burundi", "🇹🇿": "Tanzania", "🇲🇼": "Malawi", "🇿🇲": "Zambia",
    "🇿🇼": "Zimbabwe", "🇧🇼": "Botswana", "🇳🇦": "Namibia", "🇱🇸": "Lesotho", "🇸🇿": "Eswatini",
    "🇲🇬": "Madagascar", "🇲🇺": "Mauritius", "🇸🇨": "Seychelles", "🇰🇲": "Comoros", "🇨🇻": "Cape Verde",
    "🇸🇹": "Sao Tome and Principe", "🇬🇶": "Equatorial Guinea", "🇬🇦": "Gabon", "🇨🇬": "Republic of the Congo",
    "🇨🇩": "Democratic Republic of the Congo", "🇦🇴": "Angola", "🇧🇲": "Bermuda", "🇵🇷": "Puerto Rico"
}

# Tracking systems
invite_cache = {}
user_invites = {}
user_message_counts = {}
daily_reset = None
weekly_reset = None
monthly_reset = None
WFL_PATTERN = re.compile(r'\bwfl\b', re.IGNORECASE)
last_reaction_time = {}
reaction_cooldown = 1

# Country game tracking
active_games = {}

# Math game tracking
active_math_games = {}

# Group game tracking
active_group_math_games = {}
active_group_country_games = {}
active_group_scramble_games = {}
active_group_wordbomb_games = {}

# Word bomb game data
SCRAMBLE_WORDS = [
    "algorithm", "computer", "keyboard", "monitor", "software", "hardware", "network", "internet",
    "database", "programming", "javascript", "python", "discord", "gaming", "streaming", "challenge",
    "adventure", "treasure", "mystery", "fantasy", "rainbow", "butterfly", "elephant", "dolphin",
    "mountain", "ocean", "forest", "desert", "volcano", "galaxy", "planet", "asteroid", "comet",
    "telescope", "microscope", "laboratory", "experiment", "discovery", "invention", "creativity",
    "imagination", "inspiration", "motivation", "determination", "achievement", "success", "victory",
    "friendship", "kindness", "happiness", "celebration", "festival", "carnival", "fireworks",
    "chocolate", "strawberry", "pineapple", "watermelon", "hamburger", "sandwich", "restaurant",
    "university", "library", "museum", "theater", "concert", "orchestra", "symphony", "melody",
    "harmony", "rhythm", "photography", "painting", "sculpture", "architecture", "literature"
]

WORDBOMB_SEQUENCES = [
    "ing", "tion", "ent", "er", "ly", "ed", "al", "an", "re", "th", "in", "on", "at", "st", "nd",
    "ch", "sh", "ck", "ll", "ss", "ff", "pp", "tt", "dd", "mm", "nn", "rr", "bb", "gg", "zz",
    "ough", "ight", "ould", "ance", "ence", "able", "ible", "ment", "ness", "less", "ful", "ous"
]

def reset_message_counts():
    """Reset message counts based on time periods"""
    global daily_reset, weekly_reset, monthly_reset
    now = datetime.utcnow()

    if daily_reset is None or now > daily_reset:
        for user_id in user_message_counts:
            user_message_counts[user_id]['daily'] = 0
        daily_reset = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        logger.info("Reset daily message counts")

    if weekly_reset is None or now > weekly_reset:
        for user_id in user_message_counts:
            user_message_counts[user_id]['weekly'] = 0
        days_ahead = 6 - now.weekday()
        weekly_reset = (now + timedelta(days=days_ahead)).replace(hour=0, minute=0, second=0, microsecond=0)
        logger.info("Reset weekly message counts")

    if monthly_reset is None or now > monthly_reset:
        for user_id in user_message_counts:
            user_message_counts[user_id]['monthly'] = 0
        if now.month == 12:
            monthly_reset = now.replace(year=now.year + 1, month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
        else:
            monthly_reset = now.replace(month=now.month + 1, day=1, hour=0, minute=0, second=0, microsecond=0)
        logger.info("Reset monthly message counts")

async def cache_invites():
    """Cache all current invites"""
    global invite_cache
    try:
        if bot.guilds:
            invites = await bot.guilds[0].invites()
            invite_cache = {invite.code: {'uses': invite.uses, 'inviter': invite.inviter} for invite in invites}
            logger.info(f"Cached {len(invite_cache)} invites")
    except Exception as e:
        logger.error(f"Error caching invites: {e}")

def calculate_weight_multiplier(current_age, current_weight):
    if current_age not in BASE_WEIGHTS:
        return None
    base_weight_at_current_age = BASE_WEIGHTS[current_age]
    multiplier = current_weight / base_weight_at_current_age
    return multiplier

def predict_weights(current_age, current_weight, target_ages=None):
    multiplier = calculate_weight_multiplier(current_age, current_weight)
    if multiplier is None:
        return None

    if target_ages is None:
        target_ages = list(range(1, 101))

    predictions = {}
    for age in target_ages:
        if age in BASE_WEIGHTS:
            predicted_weight = BASE_WEIGHTS[age] * multiplier
            predictions[age] = round(predicted_weight, 2)

    return predictions

# Automod Ban View
class AutomodBanView(discord.ui.View):
    def __init__(self, user, message_content, channel):
        super().__init__(timeout=300)
        self.user = user
        self.message_content = message_content
        self.channel = channel

    @discord.ui.button(label="🔨 Ban User", style=discord.ButtonStyle.danger)
    async def ban_user(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.user.guild_permissions.ban_members:
            await interaction.response.send_message("❌ You don't have permission to ban users.", ephemeral=True)
            return

        try:
            await self.user.ban(reason=f"Automod violation: {self.message_content[:100]}")

            embed = discord.Embed(
                title="🔨 User Banned Successfully",
                description=f"{self.user.mention} has been banned for automod violation.",
                color=0xFFC916,
                timestamp=datetime.utcnow()
            )
            embed.add_field(name="👮 Moderator", value=interaction.user.mention, inline=True)
            embed.add_field(name="📋 Reason", value=f"Automod violation: {self.message_content[:100]}", inline=False)
            embed.set_footer(text="🔥 Game Services Automod System")

            await interaction.edit_original_response(embed=embed, view=None)

        except Exception as e:
            await interaction.response.send_message(f"❌ Error banning user: {str(e)}", ephemeral=True)

    @discord.ui.button(label="❌ Dismiss", style=discord.ButtonStyle.secondary)
    async def dismiss_report(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.user.guild_permissions.kick_members:
            await interaction.response.send_message("❌ You don't have permission to dismiss reports.", ephemeral=True)
            return

        embed = discord.Embed(
            title="❌ Automod Report Dismissed",
            description="The automod report has been dismissed by a moderator.",
            color=0x808080,
            timestamp=datetime.utcnow()
        )
        embed.add_field(name="👮 Dismissed By", value=interaction.user.mention, inline=True)
        embed.set_footer(text="🔥 Game Services Automod System")

        await interaction.edit_original_response(embed=embed, view=None)

@bot.event
async def on_ready():
    logger.info(f'{bot.user} has connected to Discord!')
    logger.info(f'Bot is in {len(bot.guilds)} guilds')

    load_pet_data()
    await cache_invites()
    reset_message_counts()

    target_channel = bot.get_channel(TARGET_CHANNEL_ID)
    if target_channel:
        logger.info(f'Monitoring channel: {target_channel.name} ({target_channel.id})')

    pet_values_channel = bot.get_channel(PET_VALUES_CHANNEL_ID)
    if pet_values_channel:
        logger.info(f'Monitoring pet values channel: {pet_values_channel.name}')

        # Scan existing messages
        try:
            message_count = 0
            async for message in pet_values_channel.history(limit=500):
                if not message.author.bot:
                    await process_pet_value_message(message)
                    message_count += 1

                    if message_count % 50 == 0:
                        await asyncio.sleep(1)

            logger.info(f'Startup scan complete! Found {len(PET_DATABASE)} pets from {message_count} messages')
            save_pet_data()

        except Exception as e:
            logger.error(f'Error during startup message scan: {e}')

@bot.event
async def on_message(message):
    if message.author.bot:
        return

    # Track message counts
    user_id = message.author.id
    if user_id not in user_message_counts:
        user_message_counts[user_id] = {'daily': 0, 'weekly': 0, 'monthly': 0, 'last_message': datetime.utcnow()}

    reset_message_counts()

    user_message_counts[user_id]['daily'] += 1
    user_message_counts[user_id]['weekly'] += 1
    user_message_counts[user_id]['monthly'] += 1
    user_message_counts[user_id]['last_message'] = datetime.utcnow()

    # Automoderation check (skip admins)
    is_admin = message.author.guild_permissions.manage_guild or message.author.guild_permissions.administrator

    if not is_admin:
        message_lower = message.content.lower()
        for banned_word in BANNED_WORDS:
            if banned_word.lower() in message_lower:
                try:
                    # Delete the message
                    await message.delete()

                    # Warn and mute the user
                    duration_minutes = 10
                    timeout_duration = timedelta(minutes=duration_minutes)
                    await message.author.timeout(timeout_duration, reason=f"Automod: Used banned word '{banned_word}'")

                    # Log in database
                    action_id = mod_db.add_moderation_action(
                        user_id=message.author.id,
                        moderator_id=bot.user.id,
                        server_id=message.guild.id,
                        action_type="warn",
                        reason=f"Automod: Used banned word '{banned_word}'"
                    )

                    mod_db.add_moderation_action(
                        user_id=message.author.id,
                        moderator_id=bot.user.id,
                        server_id=message.guild.id,
                        action_type="mute",
                        reason=f"Automod: Used banned word '{banned_word}'",
                        duration_minutes=duration_minutes
                    )

                    # Send to automod report channel
                    automod_channel = bot.get_channel(AUTOMOD_REPORT_CHANNEL_ID)
                    if automod_channel:
                        embed = discord.Embed(
                            title="⚠️ Automod Violation Detected",
                            description=f"User {message.author.mention} has been automatically warned and muted.",
                            color=0xFFC916,
                            timestamp=datetime.utcnow()
                        )
                        embed.add_field(name="👤 User", value=f"{message.author.mention} ({message.author})", inline=False)
                        embed.add_field(name="📍 Channel", value=f"{message.channel.mention}", inline=True)
                        embed.add_field(name="🚫 Triggered Word", value=f"||{banned_word}||", inline=True)
                        embed.add_field(name="💬 Message Content", value=f"||{message.content[:500]}||", inline=False)
                        embed.add_field(name="⚡ Actions Taken", value="• Warned user\n• Muted for 10 minutes\n• Message deleted", inline=False)
                        embed.set_footer(text="🔥 Game Services Automod System")

                        view = AutomodBanView(message.author, message.content, message.channel)
                        await automod_channel.send(embed=embed, view=view)

                    # DM the user
                    try:
                        dm_embed = discord.Embed(
                            title="⚠️ Automod Warning",
                            description="Your message contained inappropriate content and has been removed.",
                            color=0xFFC916,
                            timestamp=datetime.utcnow()
                        )
                        dm_embed.add_field(name="🏠 Server", value=f"{message.guild.name}", inline=True)
                        dm_embed.add_field(name="⏱️ Mute Duration", value="10 minutes", inline=True)
                        dm_embed.add_field(name="📋 Reason", value=f"Used inappropriate word: ||{banned_word}||", inline=False)
                        dm_embed.add_field(name="🚨 Appeal", value="If you believe this was a mistake, contact staff in our appeals server:\nhttps://discord.gg/ahharETNNR", inline=False)
                        dm_embed.set_footer(text="🔥 Game Services Automod System")

                        await message.author.send(embed=dm_embed)
                    except:
                        pass

                except Exception as e:
                    logger.error(f"Error in automod: {e}")

                return  # Stop processing if automod triggered

    # Check for group math game answers
    if message.channel.id in active_group_math_games:
        game = active_group_math_games[message.channel.id]
        user_id = message.author.id

        # Check if user already answered this round
        if user_id not in game['answered_this_round']:
            if message.content.strip().replace('-', '').isdigit():
                user_answer = int(message.content.strip())
                if user_answer == game['answer']:
                    # Award point
                    if user_id not in game['players']:
                        game['players'][user_id] = 0
                    game['players'][user_id] += 1
                    game['answered_this_round'].add(user_id)

                    # React to show it was correct
                    try:
                        await message.add_reaction('✅')
                    except:
                        pass

    # Check for group country game answers
    if message.channel.id in active_group_country_games:
        game = active_group_country_games[message.channel.id]
        user_id = message.author.id

        # Check if user already answered this round
        if user_id not in game['answered_this_round']:
            if message.content.lower().strip() == game['country'].lower():
                # Award point
                if user_id not in game['players']:
                    game['players'][user_id] = 0
                game['players'][user_id] += 1
                game['answered_this_round'].add(user_id)

                # React to show it was correct
                try:
                    await message.add_reaction('✅')
                except:
                    pass

    # Check for group scramble game answers
    if message.channel.id in active_group_scramble_games:
        game = active_group_scramble_games[message.channel.id]
        user_id = message.author.id

        # Check if user already answered this round
        if user_id not in game['answered_this_round']:
            if message.content.lower().strip() == game['word'].lower():
                # Award point
                if user_id not in game['players']:
                    game['players'][user_id] = 0
                game['players'][user_id] += 1
                game['answered_this_round'].add(user_id)

                # React to show it was correct
                try:
                    await message.add_reaction('✅')
                except:
                    pass

    # Check for group wordbomb game answers
    if message.channel.id in active_group_wordbomb_games:
        game = active_group_wordbomb_games[message.channel.id]
        user_id = message.author.id

        # Check if user already answered this round
        if user_id not in game['answered_this_round']:
            answer = message.content.lower().strip()
            # Enhanced validation for proper words
            if (len(answer) >= 3 and
                game['sequence'].lower() in answer and
                answer.isalpha() and
                answer not in game['used_words'] and
                is_valid_word(answer, game['sequence'])):

                # Award point
                if user_id not in game['players']:
                    game['players'][user_id] = 0
                game['players'][user_id] += 1
                game['answered_this_round'].add(user_id)
                game['used_words'].add(answer)

                # React to show it was correct
                try:
                    await message.add_reaction('✅')
                except:
                    pass

    # Monitor pet values channel FIRST (before processing commands) - INSTANT PROCESSING
    if message.channel.id == PET_VALUES_CHANNEL_ID:
        # Process immediately for instant updates
        await process_pet_value_message(message)
        logger.info(f"🚀 INSTANT PROCESSING: Pet values message processed in real-time")

    # Process commands
    await bot.process_commands(message)

    # WFL reactions
    if message.channel.id == TARGET_CHANNEL_ID:
        if WFL_PATTERN.search(message.content):
            current_time = asyncio.get_event_loop().time()
            if (message.channel.id in last_reaction_time and
                current_time - last_reaction_time[message.channel.id] < reaction_cooldown):
                return

            last_reaction_time[message.channel.id] = current_time

            reactions = ['W1', 'F1', 'L1']
            try:
                for emoji_name in reactions:
                    emoji = discord.utils.get(message.guild.emojis, name=emoji_name)
                    if emoji:
                        await message.add_reaction(emoji)
                    await asyncio.sleep(0.5)
            except Exception as e:
                logger.error(f'Error adding reactions: {e}')

@bot.command()
async def petweight(ctx, current_age: int, current_weight: float, target_age: Optional[int] = None):
    """🐾 Calculate pet weight at different ages"""
    try:
        if current_age < 1 or current_age > 100:
            await ctx.send("❌ Pet Age must be between 1 and 100")
            return

        if current_weight <= 0:
            await ctx.send("❌ Pet Weight must be greater than 0")
            return

        if target_age is not None:
            if target_age < 1 or target_age > 100:
                await ctx.send("❌ Pet Target age must be between 1 and 100")
                return

            predictions = predict_weights(current_age, current_weight, [target_age])
            if predictions is None:
                await ctx.send("❌ Invalid Pet age provided")
                return

            predicted_weight = predictions[target_age]

            embed = discord.Embed(title="🐾 Pet Weight Prediction", color=0xFFC916)
            embed.add_field(name="📊 Current Info", value=f"**Age:** {current_age} 📅\n**Weight:** {current_weight} kg ⚖️", inline=False)
            embed.add_field(name=f"🎯 Predicted Weight at Age {target_age}", value=f"**{predicted_weight} kg** ⚖️", inline=False)
            embed.set_footer(text="🔥 Game Services • Pet Weight Calculator")

            await ctx.send(embed=embed)

        else:
            predictions = predict_weights(current_age, current_weight)
            if predictions is None:
                await ctx.send("❌ Invalid age provided")
                return

            key_ages = []
            for age in range(current_age, min(current_age + 11, 101)):
                if age in predictions:
                    key_ages.append(age)

            if len(key_ages) < 10:
                for age in range(max(1, current_age - 5), current_age):
                    if age in predictions and age not in key_ages:
                        key_ages.insert(0, age)

            key_ages = sorted(key_ages)[:10]

            embed = discord.Embed(title="🐾 Pet Weight Progression", color=0xFFC916)
            embed.add_field(name="📊 Current Info", value=f"**Age:** {current_age} 📅\n**Weight:** {current_weight} kg ⚖️", inline=False)

            weight_text = ""
            for age in key_ages:
                marker = " ← 📍 **Current**" if age == current_age else ""
                weight_text += f"**Age {age}:** {predictions[age]} kg{marker}\n"

            embed.add_field(name="📈 Weight Predictions", value=weight_text, inline=False)
            embed.add_field(name="💡 Pro Tip", value="Use `gs.petweight <age> <weight> <target_age>` to predict weight at a specific age", inline=False)
            embed.set_footer(text="🔥 Game Services • Pet Weight Calculator")

            await ctx.send(embed=embed)

    except ValueError:
        await ctx.send("❌ Please provide valid numbers for age and weight")
    except Exception as e:
        logger.error(f"Error in petweight command: {e}")
        await ctx.send("❌ An error occurred while calculating weights")

@bot.command(aliases=['v', 'value', 'val'])
async def petvalue(ctx, *, pet_name: str):
    """🐾 Look up pet value information"""
    try:
        # Enhanced search
        clean_name = re.sub(r'[^\w\s]', '', pet_name).strip().lower().replace(' ', '_')

        # Direct match first
        exact_match = None
        for key, pet_data in PET_DATABASE.items():
            if key == clean_name or pet_data['name'].lower() == pet_name.lower():
                exact_match = pet_data
                break

        if exact_match:
            embed = discord.Embed(title=f"{exact_match['name']}", color=0xFFC916)
            embed.add_field(name="💰 Value", value=f"{exact_match['value']} 🪙", inline=True)
            embed.add_field(name="📊 Demand", value=f"{exact_match['demand']}", inline=True)
            embed.add_field(name="⏰ Last Updated", value="Real-time", inline=True)

            if 'image_url' in exact_match and exact_match['image_url']:
                try:
                    # Clean the image URL and ensure it's properly formatted
                    image_url = exact_match['image_url'].strip()
                    embed.set_image(url=image_url)
                    logger.info(f"✅ Successfully displaying image for {exact_match['name']}")
                except Exception as e:
                    logger.error(f"❌ Error setting image for {exact_match['name']}: {e}")
            else:
                logger.warning(f"No image available for {exact_match['name']}")

            embed.set_footer(text="🔥 Game Services • INSTANT UPDATES • AUTO-SCAN ALL MESSAGES")
            await ctx.send(embed=embed)
            return

        # Fuzzy search
        best_matches = find_best_pet_matches(pet_name, max_results=5)

        if best_matches:
            # Auto-select best match
            top_match = best_matches[0]
            pet_data = top_match[0]

            embed = discord.Embed(title=f"{pet_data['name']}", color=0xFFC916)
            embed.add_field(name="💰 Value", value=f"{pet_data['value']} 🪙", inline=True)
            embed.add_field(name="📊 Demand", value=f"{pet_data['demand']}", inline=True)
            embed.add_field(name="⏰ Last Updated", value="Real-time", inline=True)

            if 'image_url' in pet_data and pet_data['image_url']:
                try:
                    # Clean the image URL and ensure it's properly formatted
                    image_url = pet_data['image_url'].strip()
                    embed.set_image(url=image_url)
                    logger.info(f"✅ Successfully displaying image for {pet_data['name']}")
                except Exception as e:
                    logger.error(f"❌ Error setting image for {pet_data['name']}: {e}")
            else:
                logger.warning(f"No image available for {pet_data['name']}")

            # Show match quality
            footer_text = "🔥 Game Services • INSTANT UPDATES"
            if top_match[1] < 100:
                footer_text = f"🔥 Game Services • AUTO-MATCHED ({top_match[1]}% similarity)"
            embed.set_footer(text=footer_text)

            await ctx.send(embed=embed)
            logger.info(f'✅ Auto-selected match for "{pet_name}": {pet_data["name"]} ({top_match[1]}% match)')
        else:
            embed = discord.Embed(title="😔 Sorry! Pet Not Found", color=0xFFC916)
            embed.add_field(name="🔍 Search Term", value=f"`{pet_name}`", inline=False)
            embed.add_field(name="💔 Apologies", value="This pet hasn't been added to our database yet. We're constantly updating our pet values!", inline=False)
            embed.add_field(name="💡 What you can do", value="• Check spelling carefully ✏️\n• Try the full pet name 📝\n• Use `gs.petlist` to see all available pets 📋\n• Ask staff to add this pet to the values channel 🙏", inline=False)
            embed.add_field(name="📋 Examples", value="`gs.v Capybara` 🦫\n`gs.v French Fry Ferret` 🍟\n`gs.v Kitsune` 🦊", inline=False)
            embed.set_footer(text="🔥 Game Services • We'll add more pets soon!")
            await ctx.send(embed=embed)
            # React with X for not found
            try:
                await ctx.message.add_reaction('❌')
            except:
                pass

    except Exception as e:
        logger.error(f"Error in petvalue command: {e}")
        await ctx.send("❌ An error occurred while looking up pet values")

@bot.command(aliases=['pets', 'list'])
async def petlist(ctx, page: int = 1):
    """📋 List all pets in the database"""
    try:
        if not PET_DATABASE:
            await ctx.send("❌ No pets found in database")
            return

        pets_per_page = 15
        total_pets = len(PET_DATABASE)
        total_pages = (total_pets + pets_per_page - 1) // pets_per_page

        if page < 1 or page > total_pages:
            await ctx.send(f"❌ Invalid page number. Pages available: 1-{total_pages}")
            return

        start_idx = (page - 1) * pets_per_page
        end_idx = start_idx + pets_per_page

        pets = list(PET_DATABASE.values())[start_idx:end_idx]

        embed = discord.Embed(title="🐾 Pet Database", color=0xFFC916)
        embed.add_field(name="📊 Total Pets", value=f"**{total_pets}** pets 🎯", inline=True)
        embed.add_field(name="📄 Page", value=f"**{page}/{total_pages}** 📋", inline=True)
        embed.add_field(name="🔄 Auto-Updated", value="**Real-time** ⚡", inline=True)

        pet_list = ""
        for pet in pets:
            demand_emoji = {"High": "🔥", "Medium": "📈", "Low": "📉", "Extremely High": "💎", "Terrible": "💀"}.get(pet['demand'], "📊")
            pet_list += f"• **{pet['name']}** - {pet['value']} | {pet['demand']} {demand_emoji}\n"

        embed.add_field(name="🐾 Pets", value=pet_list or "No pets on this page", inline=False)

        if page < total_pages:
            embed.add_field(name="💡 Navigation", value=f"Use `gs.petlist {page + 1}` for next page ➡️\nUse `gs.v <name>` to get detailed info 🔍", inline=False)
        else:
            embed.add_field(name="💡 Usage", value="Use `gs.v <name>` to get detailed pet info 🔍", inline=False)

        embed.set_footer(text="🔥 Game Services • AUTO-SCAN ALL MESSAGES")
        await ctx.send(embed=embed)

    except Exception as e:
        logger.error(f"Error in petlist command: {e}")
        await ctx.send("❌ An error occurred while listing pets")

@bot.command(aliases=['country', 'flag', 'guess'])
async def countryguess(ctx):
    """🌍 Start a country guessing game"""
    if ctx.channel.id in active_games:
        await ctx.send("🎮 A game is already active in this channel! Wait for it to finish.")
        return

    # Select random country
    flag, country = random.choice(list(COUNTRIES_FLAGS.items()))
    active_games[ctx.channel.id] = {
        'country': country,
        'players': {},
        'round': 1,
        'max_rounds': 5,
        'start_time': datetime.utcnow()
    }

    embed = discord.Embed(
        title="🌍 Country Guessing Game Started!",
        description=f"**Round 1/5:** What country does this flag belong to? 🤔\n\n{flag}",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.add_field(name="⏰ Time Limit", value="15 seconds per round ⏱️", inline=True)
    embed.add_field(name="🎯 How to Play", value="Just type the country name! 💬", inline=True)
    embed.add_field(name="🏆 Scoring", value="First correct answer gets a point! 🥇", inline=True)
    embed.set_footer(text="🔥 Game Services • Anyone can play!")

    await ctx.send(embed=embed)

    # Wait for answers
    def check(m):
        return (m.channel == ctx.channel and
                not m.author.bot and
                m.content.lower().strip() == country.lower())

    try:
        winner_msg = await bot.wait_for('message', check=check, timeout=15.0)

        # Award point
        user_id = winner_msg.author.id
        if user_id not in active_games[ctx.channel.id]['players']:
            active_games[ctx.channel.id]['players'][user_id] = 0
        active_games[ctx.channel.id]['players'][user_id] += 1

        embed = discord.Embed(
            title="✅ Correct Answer!",
            description=f"🎉 {winner_msg.author.mention} got it right! That's **{country}**.",
            color=0xFFC916
        )
        embed.set_footer(text="🔥 Game Services • Great job!")
        await ctx.send(embed=embed)

        # Continue game or end
        if active_games[ctx.channel.id]['round'] < 5:
            await asyncio.sleep(2)
            active_games[ctx.channel.id]['round'] += 1
            await continue_country_game(ctx)
        else:
            await end_country_game(ctx)

    except asyncio.TimeoutError:
        embed = discord.Embed(
            title="⏰ Time's Up!",
            description=f"No one got it! The answer was **{country}** {flag}",
            color=0xFFC916
        )
        embed.set_footer(text="🔥 Game Services • Better luck next time!")
        await ctx.send(embed=embed)

        if active_games[ctx.channel.id]['round'] < 5:
            await asyncio.sleep(2)
            active_games[ctx.channel.id]['round'] += 1
            await continue_country_game(ctx)
        else:
            await end_country_game(ctx)

async def continue_country_game(ctx):
    """Continue the country guessing game"""
    if ctx.channel.id not in active_games:
        return

    game = active_games[ctx.channel.id]
    flag, country = random.choice(list(COUNTRIES_FLAGS.items()))
    game['country'] = country

    embed = discord.Embed(
        title="🌍 Country Guessing Game",
        description=f"**Round {game['round']}/5:** What country does this flag belong to? 🤔\n\n{flag}",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.add_field(name="⏰ Time Limit", value="15 seconds ⏱️", inline=True)
    embed.add_field(name="🏆 Current Scores", value="\n".join([f"<@{uid}>: {score} 🎯" for uid, score in game['players'].items()]) if game['players'] else "No scores yet 📊", inline=True)
    embed.set_footer(text="🔥 Game Services • Keep guessing!")

    await ctx.send(embed=embed)

    def check(m):
        return (m.channel == ctx.channel and
                not m.author.bot and
                m.content.lower().strip() == country.lower())

    try:
        winner_msg = await bot.wait_for('message', check=check, timeout=15.0)

        user_id = winner_msg.author.id
        if user_id not in game['players']:
            game['players'][user_id] = 0
        game['players'][user_id] += 1

        embed = discord.Embed(
            title="✅ Correct Answer!",
            description=f"🎉 {winner_msg.author.mention} got it right! That's **{country}**.",
            color=0xFFC916
        )
        await ctx.send(embed=embed)

        if game['round'] < 5:
            await asyncio.sleep(2)
            game['round'] += 1
            await continue_country_game(ctx)
        else:
            await end_country_game(ctx)

    except asyncio.TimeoutError:
        embed = discord.Embed(
            title="⏰ Time's Up!",
            description=f"No one got it! The answer was **{country}** {flag}",
            color=0xFFC916
        )
        await ctx.send(embed=embed)

        if game['round'] < 5:
            await asyncio.sleep(2)
            game['round'] += 1
            await continue_country_game(ctx)
        else:
            await end_country_game(ctx)

async def end_country_game(ctx):
    """End the country guessing game and show results"""
    if ctx.channel.id not in active_games:
        return

    game = active_games[ctx.channel.id]

    if not game['players']:
        embed = discord.Embed(
            title="🎮 Game Over!",
            description="No one scored any points! Better luck next time! 😅",
            color=0xFFC916
        )
        embed.set_footer(text="🔥 Game Services • Thanks for playing!")
    else:
        # Sort players by score
        sorted_players = sorted(game['players'].items(), key=lambda x: x[1], reverse=True)

        leaderboard = ""
        for i, (user_id, score) in enumerate(sorted_players, 1):
            medal = "🥇" if i == 1 else "🥈" if i == 2 else "🥉" if i == 3 else f"{i}."
            leaderboard += f"{medal} <@{user_id}>: **{score}** points\n"

        embed = discord.Embed(
            title="🎮 Game Over! Final Scores:",
            description=leaderboard,
            color=0xFFC916,
            timestamp=datetime.utcnow()
        )

        if sorted_players:
            winner_id = sorted_players[0][0]
            winner_score = sorted_players[0][1]
            embed.add_field(name="🏆 Winner", value=f"🎉 <@{winner_id}> with **{winner_score}** points!", inline=False)

        embed.add_field(name="🔄 Play Again", value="Use `gs.countryguess` to start a new game! 🌍", inline=False)
        embed.set_footer(text="🔥 Game Services • Thanks for playing!")

    await ctx.send(embed=embed)
    del active_games[ctx.channel.id]

@bot.command(name="mathquestions", aliases=['math', 'mathgame', 'mathquiz'])
async def mathquestions(ctx):
    """🧮 Start a math questions game"""
    if ctx.channel.id in active_math_games:
        await ctx.send("🎮 A math game is already active in this channel! Wait for it to finish.")
        return

    # Generate first math question
    num1, num2, operation, answer = generate_math_question()
    active_math_games[ctx.channel.id] = {
        'answer': answer,
        'players': {},
        'round': 1,
        'max_rounds': 5,
        'start_time': datetime.utcnow()
    }

    embed = discord.Embed(
        title="🧮 Math Questions Game Started!",
        description=f"**Round 1/5:** What is the answer to this equation? 🤔\n\n**{num1} {operation} {num2} = ?**",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.add_field(name="⏰ Time Limit", value="15 seconds per round ⏱️", inline=True)
    embed.add_field(name="🎯 How to Play", value="Just type the number! 💬", inline=True)
    embed.add_field(name="🏆 Scoring", value="First correct answer gets a point! 🥇", inline=True)
    embed.set_footer(text="🔥 Game Services • Anyone can play!")

    await ctx.send(embed=embed)

    # Wait for answers
    def check(m):
        return (m.channel == ctx.channel and
                not m.author.bot and
                m.content.strip().replace('-', '').isdigit() and
                int(m.content.strip()) == answer)

    try:
        winner_msg = await bot.wait_for('message', check=check, timeout=15.0)

        # Award point
        user_id = winner_msg.author.id
        if user_id not in active_math_games[ctx.channel.id]['players']:
            active_math_games[ctx.channel.id]['players'][user_id] = 0
        active_math_games[ctx.channel.id]['players'][user_id] += 1

        embed = discord.Embed(
            title="✅ Correct Answer!",
            description=f"🎉 {winner_msg.author.mention} got it right! The answer was **{answer}**.",
            color=0xFFC916
        )
        embed.set_footer(text="🔥 Game Services • Great job!")
        await ctx.send(embed=embed)

        # Continue game or end
        if active_math_games[ctx.channel.id]['round'] < 5:
            await asyncio.sleep(2)
            active_math_games[ctx.channel.id]['round'] += 1
            await continue_math_game(ctx)
        else:
            await end_math_game(ctx)

    except asyncio.TimeoutError:
        embed = discord.Embed(
            title="⏰ Time's Up!",
            description=f"No one got it! The answer was **{answer}**",
            color=0xFFC916
        )
        embed.set_footer(text="🔥 Game Services • Better luck next time!")
        await ctx.send(embed=embed)

        if active_math_games[ctx.channel.id]['round'] < 5:
            await asyncio.sleep(2)
            active_math_games[ctx.channel.id]['round'] += 1
            await continue_math_game(ctx)
        else:
            await end_math_game(ctx)

def generate_math_question():
    """Generate a random math question"""
    operations = ['+', '-', '*', '/']
    operation = random.choice(operations)

    if operation == '+':
        num1 = random.randint(10, 100)
        num2 = random.randint(10, 100)
        answer = num1 + num2
    elif operation == '-':
        num1 = random.randint(20, 100)
        num2 = random.randint(10, num1)  # Ensure positive result
        answer = num1 - num2
    elif operation == '*':
        num1 = random.randint(2, 15)
        num2 = random.randint(2, 15)
        answer = num1 * num2
    else:  # division
        answer = random.randint(2, 20)
        num2 = random.randint(2, 12)
        num1 = answer * num2  # Ensure clean division
        operation = '÷'

    return num1, num2, operation, answer

async def continue_math_game(ctx):
    """Continue the math game"""
    if ctx.channel.id not in active_math_games:
        return

    game = active_math_games[ctx.channel.id]
    num1, num2, operation, answer = generate_math_question()
    game['answer'] = answer

    embed = discord.Embed(
        title="🧮 Math Questions Game",
        description=f"**Round {game['round']}/5:** What is the answer to this equation? 🤔\n\n**{num1} {operation} {num2} = ?**",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.add_field(name="⏰ Time Limit", value="15 seconds ⏱️", inline=True)
    embed.add_field(name="🏆 Current Scores", value="\n".join([f"<@{uid}>: {score} 🎯" for uid, score in game['players'].items()]) if game['players'] else "No scores yet 📊", inline=True)
    embed.set_footer(text="🔥 Game Services • Keep calculating!")

    await ctx.send(embed=embed)

    def check(m):
        return (m.channel == ctx.channel and
                not m.author.bot and
                m.content.strip().replace('-', '').isdigit() and
                int(m.content.strip()) == answer)

    try:
        winner_msg = await bot.wait_for('message', check=check, timeout=15.0)

        user_id = winner_msg.author.id
        if user_id not in game['players']:
            game['players'][user_id] = 0
        game['players'][user_id] += 1

        embed = discord.Embed(
            title="✅ Correct Answer!",
            description=f"🎉 {winner_msg.author.mention} got it right! The answer was **{answer}**.",
            color=0xFFC916
        )
        await ctx.send(embed=embed)

        if game['round'] < 5:
            await asyncio.sleep(2)
            game['round'] += 1
            await continue_math_game(ctx)
        else:
            await end_math_game(ctx)

    except asyncio.TimeoutError:
        embed = discord.Embed(
            title="⏰ Time's Up!",
            description=f"No one got it! The answer was **{answer}**",
            color=0xFFC916
        )
        await ctx.send(embed=embed)

        if game['round'] < 5:
            await asyncio.sleep(2)
            game['round'] += 1
            await continue_math_game(ctx)
        else:
            await end_math_game(ctx)

async def end_math_game(ctx):
    """End the math game and show results"""
    if ctx.channel.id not in active_math_games:
        return

    game = active_math_games[ctx.channel.id]

    if not game['players']:
        embed = discord.Embed(
            title="🎮 Game Over!",
            description="No one scored any points! Better luck next time! 😅",
            color=0xFFC916
        )
        embed.set_footer(text="🔥 Game Services • Thanks for playing!")
    else:
        # Sort players by score
        sorted_players = sorted(game['players'].items(), key=lambda x: x[1], reverse=True)

        leaderboard = ""
        for i, (user_id, score) in enumerate(sorted_players, 1):
            medal = "🥇" if i == 1 else "🥈" if i == 2 else "🥉" if i == 3 else f"{i}."
            leaderboard += f"{medal} <@{user_id}>: **{score}** points\n"

        embed = discord.Embed(
            title="🎮 Game Over! Final Scores:",
            description=leaderboard,
            color=0xFFC916,
            timestamp=datetime.utcnow()
        )

        if sorted_players:
            winner_id = sorted_players[0][0]
            winner_score = sorted_players[0][1]
            embed.add_field(name="🏆 Winner", value=f"🎉 <@{winner_id}> with **{winner_score}** points!", inline=False)

        embed.add_field(name="🔄 Play Again", value="Use `gs.mathquestions` to start a new game! 🧮", inline=False)
        embed.set_footer(text="🔥 Game Services • Thanks for playing!")

    await ctx.send(embed=embed)
    del active_math_games[ctx.channel.id]

@bot.command(name="groupmath", aliases=['gmath', 'groupmathgame', 'mgame'])
async def group_math_game(ctx):
    """🧮 Start a group math game where everyone can participate"""
    if ctx.channel.id in active_group_math_games:
        await ctx.send("🎮 A group math game is already active in this channel! Wait for it to finish.")
        return

    # Create participation embed
    embed = discord.Embed(
        title="🧮 Group Math Game - Join Now!",
        description="React with ✅ to participate in the group math challenge!\n\n**20 seconds to join...**",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.add_field(name="🎯 How to Play", value="Answer math questions as fast as you can! 💬", inline=True)
    embed.add_field(name="🏆 Scoring", value="1 point for each correct answer! 🥇", inline=True)
    embed.add_field(name="📊 Rounds", value="10 questions total 📝", inline=True)
    embed.set_footer(text="🔥 Game Services • React to join!")

    message = await ctx.send(embed=embed)
    
    # Bot reacts first
    await message.add_reaction("✅")
    
    # Wait 20 seconds for reactions
    await asyncio.sleep(20)
    
    # Get participants
    updated_message = await ctx.channel.fetch_message(message.id)
    participants = set()
    for reaction in updated_message.reactions:
        if str(reaction.emoji) == "✅":
            async for user in reaction.users():
                if not user.bot:
                    participants.add(user.id)
    
    if not participants:
        await ctx.send("❌ No one joined the game! Better luck next time.")
        return

    # Generate first math question
    num1, num2, operation, answer = generate_math_question()
    active_group_math_games[ctx.channel.id] = {
        'answer': answer,
        'players': {},
        'round': 1,
        'max_rounds': 10,
        'start_time': datetime.utcnow(),
        'answered_this_round': set(),
        'participants': participants
    }

    embed = discord.Embed(
        title="🧮 Group Math Game Started!",
        description=f"**Round 1/10:** 🤔\n\n**{num1} {operation} {num2} = ?**",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.add_field(name="⏰ Time Limit", value="20 seconds per round ⏱️", inline=True)
    embed.add_field(name="👥 Players", value=f"{len(participants)} joined! 🎯", inline=True)
    embed.add_field(name="🏆 Scoring", value="1 point for each correct answer! 🥇", inline=True)
    embed.set_footer(text="🔥 Game Services • Group Math Challenge!")

    await ctx.send(embed=embed)

    # Wait for answers
    await asyncio.sleep(20)  # Give 20 seconds for everyone to answer
    await continue_group_math_game(ctx)

@bot.command(name="groupcountriesquiz", aliases=['gcountry', 'groupcountry', 'gcountries', 'countrygame', 'countries', 'flags'])
async def group_country_quiz(ctx):
    """🌍 Start a group countries quiz where everyone can participate"""
    if ctx.channel.id in active_group_country_games:
        await ctx.send("🎮 A group countries quiz is already active in this channel! Wait for it to finish.")
        return

    # Create participation embed
    embed = discord.Embed(
        title="🌍 Group Countries Quiz - Join Now!",
        description="React with ✅ to participate in the geography challenge!\n\n**20 seconds to join...**",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.add_field(name="🎯 How to Play", value="Guess country names from flags! 🏳️", inline=True)
    embed.add_field(name="🏆 Scoring", value="1 point for each correct guess! 🥇", inline=True)
    embed.add_field(name="📊 Rounds", value="10 flags total 🌍", inline=True)
    embed.set_footer(text="🔥 Game Services • React to join!")

    message = await ctx.send(embed=embed)
    
    # Bot reacts first
    await message.add_reaction("✅")
    
    # Wait 20 seconds for reactions
    await asyncio.sleep(20)
    
    # Get participants
    updated_message = await ctx.channel.fetch_message(message.id)
    participants = set()
    for reaction in updated_message.reactions:
        if str(reaction.emoji) == "✅":
            async for user in reaction.users():
                if not user.bot:
                    participants.add(user.id)
    
    if not participants:
        await ctx.send("❌ No one joined the game! Better luck next time.")
        return

    # Select random country
    flag, country = random.choice(list(COUNTRIES_FLAGS.items()))
    active_group_country_games[ctx.channel.id] = {
        'country': country,
        'players': {},
        'round': 1,
        'max_rounds': 10,
        'start_time': datetime.utcnow(),
        'answered_this_round': set(),
        'participants': participants
    }

    embed = discord.Embed(
        title="🌍 Group Countries Quiz Started!",
        description=f"**Round 1/10:** Guess this country! 🤔\n\n{flag}",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.add_field(name="⏰ Time Limit", value="20 seconds per round ⏱️", inline=True)
    embed.add_field(name="👥 Players", value=f"{len(participants)} joined! 🎯", inline=True)
    embed.add_field(name="🏆 Scoring", value="1 point for each correct answer! 🥇", inline=True)
    embed.set_footer(text="🔥 Game Services • Group Geography Challenge!")

    await ctx.send(embed=embed)

    # Wait for answers
    await asyncio.sleep(20)  # Give 20 seconds for everyone to answer
    await continue_group_country_game(ctx)

async def continue_group_math_game(ctx):
    """Continue the group math game"""
    if ctx.channel.id not in active_group_math_games:
        return

    game = active_group_math_games[ctx.channel.id]

    # Show who got the last question right
    if game['answered_this_round']:
        correct_users = [f"<@{uid}>" for uid in game['answered_this_round']]
        embed = discord.Embed(
            title="✅ Correct Answers!",
            description=f"🎉 **{len(correct_users)}** players got it right!\n{', '.join(correct_users)}",
            color=0xFFC916
        )
        embed.add_field(name="📊 Answer", value=f"**{game['answer']}**", inline=True)
        await ctx.send(embed=embed)
        await asyncio.sleep(2)

    if game['round'] >= game['max_rounds']:
        await end_group_math_game(ctx)
        return

    # Clear answered set for new round
    game['answered_this_round'].clear()
    game['round'] += 1

    # Generate new question
    num1, num2, operation, answer = generate_math_question()
    game['answer'] = answer

    embed = discord.Embed(
        title="🧮 Group Math Game",
        description=f"**Round {game['round']}/10:** What's the answer? 🤔\n\n**{num1} {operation} {num2} = ?**",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.add_field(name="⏰ Time Limit", value="15 seconds ⏱️", inline=True)
    embed.add_field(name="👥 Players", value=f"{len(game['players'])} participating 🎯", inline=True)
    embed.set_footer(text="🔥 Game Services • Keep calculating!")

    await ctx.send(embed=embed)
    await asyncio.sleep(20)
    await continue_group_math_game(ctx)

async def continue_group_country_game(ctx):
    """Continue the group country game"""
    if ctx.channel.id not in active_group_country_games:
        return

    game = active_group_country_games[ctx.channel.id]

    # Show who got the last question right
    if game['answered_this_round']:
        correct_users = [f"<@{uid}>" for uid in game['answered_this_round']]
        embed = discord.Embed(
            title="✅ Correct Answers!",
            description=f"🎉 **{len(correct_users)}** players got it right!\n{', '.join(correct_users)}",
            color=0xFFC916
        )
        embed.add_field(name="🌍 Answer", value=f"**{game['country']}**", inline=True)
        await ctx.send(embed=embed)
        await asyncio.sleep(2)

    if game['round'] >= game['max_rounds']:
        await end_group_country_game(ctx)
        return

    # Clear answered set for new round
    game['answered_this_round'].clear()
    game['round'] += 1

    # Generate new country
    flag, country = random.choice(list(COUNTRIES_FLAGS.items()))
    game['country'] = country

    embed = discord.Embed(
        title="🌍 Group Countries Quiz",
        description=f"**Round {game['round']}/10:** What country is this? 🤔\n\n{flag}",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.add_field(name="⏰ Time Limit", value="15 seconds ⏱️", inline=True)
    embed.add_field(name="👥 Players", value=f"{len(game['players'])} participating 🎯", inline=True)
    embed.set_footer(text="🔥 Game Services • Keep guessing!")

    await ctx.send(embed=embed)
    await asyncio.sleep(20)
    await continue_group_country_game(ctx)

async def end_group_math_game(ctx):
    """End the group math game and show leaderboard"""
    if ctx.channel.id not in active_group_math_games:
        return

    game = active_group_math_games[ctx.channel.id]

    if not game['players']:
        embed = discord.Embed(
            title="🎮 Group Math Game Over!",
            description="No one participated! Better luck next time! 😅",
            color=0xFFC916
        )
        embed.set_footer(text="🔥 Game Services • Thanks for playing!")
    else:
        # Sort players by score
        sorted_players = sorted(game['players'].items(), key=lambda x: x[1], reverse=True)

        leaderboard = ""
        for i, (user_id, score) in enumerate(sorted_players, 1):
            medal = "🥇" if i == 1 else "🥈" if i == 2 else "🥉" if i == 3 else f"{i}."
            percentage = int((score / game['max_rounds']) * 100)
            leaderboard += f"{medal} <@{user_id}>: **{score}/{game['max_rounds']}** ({percentage}%)\n"

        embed = discord.Embed(
            title="🎮 Group Math Game Over! Final Leaderboard:",
            description=leaderboard,
            color=0xFFC916,
            timestamp=datetime.utcnow()
        )

        if sorted_players:
            winner_id = sorted_players[0][0]
            winner_score = sorted_players[0][1]
            embed.add_field(name="🏆 Winner", value=f"🎉 <@{winner_id}> with **{winner_score}** points!", inline=False)

        embed.add_field(name="📊 Game Stats", value=f"**{len(game['players'])}** total participants\n**{game['max_rounds']}** questions asked", inline=True)
        embed.add_field(name="🔄 Play Again", value="Use `gs.groupmath` to start a new game! 🧮", inline=False)
        embed.set_footer(text="🔥 Game Services • Thanks for playing!")

    await ctx.send(embed=embed)
    del active_group_math_games[ctx.channel.id]

async def end_group_country_game(ctx):
    """End the group country game and show leaderboard"""
    if ctx.channel.id not in active_group_country_games:
        return

    game = active_group_country_games[ctx.channel.id]

    if not game['players']:
        embed = discord.Embed(
            title="🎮 Group Countries Quiz Over!",
            description="No one participated! Better luck next time! 😅",
            color=0xFFC916
        )
        embed.set_footer(text="🔥 Game Services • Thanks for playing!")
    else:
        # Sort players by score
        sorted_players = sorted(game['players'].items(), key=lambda x: x[1], reverse=True)

        leaderboard = ""
        for i, (user_id, score) in enumerate(sorted_players, 1):
            medal = "🥇" if i == 1 else "🥈" if i == 2 else "🥉" if i == 3 else f"{i}."
            percentage = int((score / game['max_rounds']) * 100)
            leaderboard += f"{medal} <@{user_id}>: **{score}/{game['max_rounds']}** ({percentage}%)\n"

        embed = discord.Embed(
            title="🎮 Group Countries Quiz Over! Final Leaderboard:",
            description=leaderboard,
            color=0xFFC916,
            timestamp=datetime.utcnow()
        )

        if sorted_players:
            winner_id = sorted_players[0][0]
            winner_score = sorted_players[0][1]
            embed.add_field(name="🏆 Winner", value=f"🎉 <@{winner_id}> with **{winner_score}** points!", inline=False)

        embed.add_field(name="📊 Game Stats", value=f"**{len(game['players'])}** total participants\n**{game['max_rounds']}** questions asked", inline=True)
        embed.add_field(name="🔄 Play Again", value="Use `gs.groupcountriesquiz` to start a new game! 🌍", inline=False)
        embed.set_footer(text="🔥 Game Services • Thanks for playing!")

    await ctx.send(embed=embed)
    del active_group_country_games[ctx.channel.id]

@bot.command(name="groupscramble", aliases=['gscramble', 'groupunscramble', 'gunscramble', 'scramble', 'unscramble', 'wordgame'])
async def group_scramble_game(ctx):
    """🔤 Start a group word scramble game where everyone can participate"""
    if ctx.channel.id in active_group_scramble_games:
        await ctx.send("🎮 A group scramble game is already active in this channel! Wait for it to finish.")
        return

    # Create participation embed
    embed = discord.Embed(
        title="🔤 Group Word Scramble - Join Now!",
        description="React with ✅ to participate in the word scramble challenge!\n\n**20 seconds to join...**",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.add_field(name="🎯 How to Play", value="Unscramble mixed up words! 🔤", inline=True)
    embed.add_field(name="🏆 Scoring", value="1 point for each word solved! 🥇", inline=True)
    embed.add_field(name="📊 Rounds", value="10 words total 📝", inline=True)
    embed.set_footer(text="🔥 Game Services • React to join!")

    message = await ctx.send(embed=embed)
    
    # Bot reacts first
    await message.add_reaction("✅")
    
    # Wait 20 seconds for reactions
    await asyncio.sleep(20)
    
    # Get participants
    updated_message = await ctx.channel.fetch_message(message.id)
    participants = set()
    for reaction in updated_message.reactions:
        if str(reaction.emoji) == "✅":
            async for user in reaction.users():
                if not user.bot:
                    participants.add(user.id)
    
    if not participants:
        await ctx.send("❌ No one joined the game! Better luck next time.")
        return

    # Select random word and scramble it
    word = random.choice(SCRAMBLE_WORDS)
    scrambled = scramble_word(word)

    active_group_scramble_games[ctx.channel.id] = {
        'word': word,
        'scrambled': scrambled,
        'players': {},
        'round': 1,
        'max_rounds': 10,
        'start_time': datetime.utcnow(),
        'answered_this_round': set(),
        'participants': participants
    }

    embed = discord.Embed(
        title="🔤 Group Word Scramble Started!",
        description=f"**Round 1/10:** Unscramble this word! 🤔\n\n**{scrambled.upper()}**",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.add_field(name="⏰ Time Limit", value="20 seconds per round ⏱️", inline=True)
    embed.add_field(name="👥 Players", value=f"{len(participants)} joined! 🎯", inline=True)
    embed.add_field(name="💡 Hint", value=f"The word has **{len(word)}** letters", inline=True)
    embed.set_footer(text="🔥 Game Services • Group Word Challenge!")

    await ctx.send(embed=embed)

    # Wait for answers
    await asyncio.sleep(20)  # Give 20 seconds for everyone to answer
    await continue_group_scramble_game(ctx)

def scramble_word(word):
    """Scramble a word by shuffling its letters"""
    word_list = list(word)
    random.shuffle(word_list)
    scrambled = ''.join(word_list)

    # Make sure it's actually scrambled
    attempts = 0
    while scrambled.lower() == word.lower() and attempts < 10:
        random.shuffle(word_list)
        scrambled = ''.join(word_list)
        attempts += 1

    return scrambled

def is_valid_word(word, sequence):
    """Validate that a word is proper for wordbomb (prevents cheating like 'chhhh')"""
    # Basic checks
    if len(word) < 3:
        return False

    # Must contain the sequence
    if sequence.lower() not in word.lower():
        return False

    # Check for excessive repetition (like "chhhh") - STRICT VALIDATION
    char_counts = {}
    for char in word:
        char_counts[char] = char_counts.get(char, 0) + 1

    # For sequences like "ch", prevent words like "chhhh" by limiting consecutive repeats
    sequence_chars = set(sequence.lower())
    for char in sequence_chars:
        if char in char_counts and char_counts[char] > 2:
            # Special case: if the sequence is just repeated chars (like "chhhh"), reject it
            if word.lower().count(char * 3) > 0:  # 3+ consecutive same chars
                return False

    # No single character should appear more than 3 times total
    max_repeats = max(char_counts.values())
    if max_repeats > 3:
        return False

    # Prevent words that are just the sequence repeated
    if word.lower() == sequence.lower() * (len(word) // len(sequence)):
        return False

    # Check for reasonable word structure (vowels and consonants)
    vowels = set('aeiou')
    has_vowel = any(char in vowels for char in word)
    has_consonant = any(char not in vowels and char.isalpha() for char in word)

    # Must have at least one vowel and one consonant for longer words
    if len(word) > 3 and not (has_vowel and has_consonant):
        return False

    # Prevent nonsense words that are just repeated characters
    unique_chars = len(set(word.lower()))
    if unique_chars < 2 and len(word) > 3:  # Words like "aaaa" or "bbbb"
        return False

    return True

async def continue_group_scramble_game(ctx):
    """Continue the group scramble game"""
    if ctx.channel.id not in active_group_scramble_games:
        return

    game = active_group_scramble_games[ctx.channel.id]

    # Show who got the last question right
    if game['answered_this_round']:
        correct_users = [f"<@{uid}>" for uid in game['answered_this_round']]
        embed = discord.Embed(
            title="✅ Correct Answers!",
            description=f"🎉 **{len(correct_users)}** players got it right!\n{', '.join(correct_users)}",
            color=0xFFC916
        )
        embed.add_field(name="📝 Answer", value=f"**{game['word'].upper()}**", inline=True)
        await ctx.send(embed=embed)
        await asyncio.sleep(2)

    if game['round'] >= game['max_rounds']:
        await end_group_scramble_game(ctx)
        return

    # Clear answered set for new round
    game['answered_this_round'].clear()
    game['round'] += 1

    # Generate new scramble
    word = random.choice(SCRAMBLE_WORDS)
    scrambled = scramble_word(word)
    game['word'] = word
    game['scrambled'] = scrambled

    embed = discord.Embed(
        title="🔤 Group Word Scramble",
        description=f"**Round {game['round']}/10:** Unscramble this word! 🤔\n\n**{scrambled.upper()}**",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.add_field(name="⏰ Time Limit", value="20 seconds ⏱️", inline=True)
    embed.add_field(name="👥 Players", value=f"{len(game['players'])} participating 🎯", inline=True)
    embed.add_field(name="💡 Hint", value=f"The word has **{len(word)}** letters", inline=False)
    embed.set_footer(text="🔥 Game Services • Keep unscrambling!")

    await ctx.send(embed=embed)
    await asyncio.sleep(20)
    await continue_group_scramble_game(ctx)

async def end_group_scramble_game(ctx):
    """End the group scramble game and show leaderboard"""
    if ctx.channel.id not in active_group_scramble_games:
        return

    game = active_group_scramble_games[ctx.channel.id]

    if not game['players']:
        embed = discord.Embed(
            title="🎮 Group Word Scramble Over!",
            description="No one participated! Better luck next time! 😅",
            color=0xFFC916
        )
        embed.set_footer(text="🔥 Game Services • Thanks for playing!")
    else:
        # Sort players by score
        sorted_players = sorted(game['players'].items(), key=lambda x: x[1], reverse=True)

        leaderboard = ""
        for i, (user_id, score) in enumerate(sorted_players, 1):
            medal = "🥇" if i == 1 else "🥈" if i == 2 else "🥉" if i == 3 else f"{i}."
            percentage = int((score / game['max_rounds']) * 100)
            leaderboard += f"{medal} <@{user_id}>: **{score}/{game['max_rounds']}** ({percentage}%)\n"

        embed = discord.Embed(
            title="🎮 Group Word Scramble Over! Final Leaderboard:",
            description=leaderboard,
            color=0xFFC916,
            timestamp=datetime.utcnow()
        )

        if sorted_players:
            winner_id = sorted_players[0][0]
            winner_score = sorted_players[0][1]
            embed.add_field(name="🏆 Winner", value=f"🎉 <@{winner_id}> with **{winner_score}** words!", inline=False)

        embed.add_field(name="📊 Game Stats", value=f"**{len(game['players'])}** total participants\n**{game['max_rounds']}** words scrambled", inline=True)
        embed.add_field(name="🔄 Play Again", value="Use `gs.groupscramble` to start a new game! 🔤", inline=False)
        embed.set_footer(text="🔥 Game Services • Thanks for playing!")

    await ctx.send(embed=embed)
    del active_group_scramble_games[ctx.channel.id]

@bot.command(name="groupwordbomb", aliases=['gwordbomb', 'groupbomb', 'gbomb', 'wordbomb', 'bomb'])
async def group_wordbomb_game(ctx):
    """💣 Start a group word bomb game where everyone can participate"""
    if ctx.channel.id in active_group_wordbomb_games:
        await ctx.send("🎮 A group word bomb game is already active in this channel! Wait for it to finish.")
        return

    # Create participation embed
    embed = discord.Embed(
        title="💣 Group Word Bomb - Join Now!",
        description="React with ✅ to participate in the word bomb challenge!\n\n**20 seconds to join...**",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.add_field(name="🎯 How to Play", value="Make words with given letter sequences! 💣", inline=True)
    embed.add_field(name="🏆 Scoring", value="1 point for each valid word! 🥇", inline=True)
    embed.add_field(name="📊 Rounds", value="10 sequences total 💥", inline=True)
    embed.set_footer(text="🔥 Game Services • React to join!")

    message = await ctx.send(embed=embed)
    
    # Bot reacts first
    await message.add_reaction("✅")
    
    # Wait 20 seconds for reactions
    await asyncio.sleep(20)
    
    # Get participants
    updated_message = await ctx.channel.fetch_message(message.id)
    participants = set()
    for reaction in updated_message.reactions:
        if str(reaction.emoji) == "✅":
            async for user in reaction.users():
                if not user.bot:
                    participants.add(user.id)
    
    if not participants:
        await ctx.send("❌ No one joined the game! Better luck next time.")
        return

    # Select random letter sequence
    sequence = random.choice(WORDBOMB_SEQUENCES)

    active_group_wordbomb_games[ctx.channel.id] = {
        'sequence': sequence,
        'players': {},
        'round': 1,
        'max_rounds': 10,
        'start_time': datetime.utcnow(),
        'answered_this_round': set(),
        'used_words': set(),
        'participants': participants
    }

    embed = discord.Embed(
        title="💣 Group Word Bomb Started!",
        description=f"**Round 1/10:** Make words containing! 💥\n\n**{sequence.upper()}**",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.add_field(name="⏰ Time Limit", value="25 seconds per round ⏱️", inline=True)
    embed.add_field(name="👥 Players", value=f"{len(participants)} joined! 🎯", inline=True)
    embed.add_field(name="📋 Rules", value="At least 3 letters, no repeats!", inline=True)
    embed.set_footer(text="🔥 Game Services • Group Word Bomb!")

    await ctx.send(embed=embed)

    # Wait for answers
    await asyncio.sleep(25)  # Give 25 seconds for everyone to answer
    await continue_group_wordbomb_game(ctx)

async def continue_group_wordbomb_game(ctx):
    """Continue the group word bomb game"""
    if ctx.channel.id not in active_group_wordbomb_games:
        return

    game = active_group_wordbomb_games[ctx.channel.id]

    # Show who got words this round
    if game['answered_this_round']:
        correct_users = [f"<@{uid}>" for uid in game['answered_this_round']]
        embed = discord.Embed(
            title="💥 Words Found!",
            description=f"🎉 **{len(correct_users)}** players found valid words!\n{', '.join(correct_users)}",
            color=0xFFC916
        )
        embed.add_field(name="🔤 Sequence", value=f"**{game['sequence'].upper()}**", inline=True)
        embed.add_field(name="📊 Words Found", value=f"**{len(game['used_words'])}** total", inline=True)
        await ctx.send(embed=embed)
        await asyncio.sleep(2)

    if game['round'] >= game['max_rounds']:
        await end_group_wordbomb_game(ctx)
        return

    # Clear answered set for new round but keep used words
    game['answered_this_round'].clear()
    game['round'] += 1

    # Generate new sequence
    sequence = random.choice(WORDBOMB_SEQUENCES)
    game['sequence'] = sequence
    game['used_words'].clear()  # Reset used words for new sequence

    embed = discord.Embed(
        title="💣 Group Word Bomb",
        description=f"**Round {game['round']}/10:** Make words containing! 💥\n\n**{sequence.upper()}**",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.add_field(name="⏰ Time Limit", value="25 seconds ⏱️", inline=True)
    embed.add_field(name="👥 Players", value=f"{len(game['players'])} participating 🎯", inline=True)
    embed.add_field(name="📋 Remember", value="At least 3 letters, no repeats!", inline=False)
    embed.set_footer(text="🔥 Game Services • Keep bombing!")

    await ctx.send(embed=embed)
    await asyncio.sleep(25)
    await continue_group_wordbomb_game(ctx)

async def end_group_wordbomb_game(ctx):
    """End the group word bomb game and show leaderboard"""
    if ctx.channel.id not in active_group_wordbomb_games:
        return

    game = active_group_wordbomb_games[ctx.channel.id]

    if not game['players']:
        embed = discord.Embed(
            title="🎮 Group Word Bomb Over!",
            description="No one participated! Better luck next time! 😅",
            color=0xFFC916
        )
        embed.set_footer(text="🔥 Game Services • Thanks for playing!")
    else:
        # Sort players by score
        sorted_players = sorted(game['players'].items(), key=lambda x: x[1], reverse=True)

        leaderboard = ""
        for i, (user_id, score) in enumerate(sorted_players, 1):
            medal = "🥇" if i == 1 else "🥈" if i == 2 else "🥉" if i == 3 else f"{i}."
            leaderboard += f"{medal} <@{user_id}>: **{score}** words found\n"

        embed = discord.Embed(
            title="🎮 Group Word Bomb Over! Final Leaderboard:",
            description=leaderboard,
            color=0xFFC916,
            timestamp=datetime.utcnow()
        )

        if sorted_players:
            winner_id = sorted_players[0][0]
            winner_score = sorted_players[0][1]
            embed.add_field(name="🏆 Winner", value=f"🎉 <@{winner_id}> with **{winner_score}** words!", inline=False)

        embed.add_field(name="📊 Game Stats", value=f"**{len(game['players'])}** total participants\n**{game['max_rounds']}** sequences bombed", inline=True)
        embed.add_field(name="🔄 Play Again", value="Use `gs.groupwordbomb` to start a new game! 💣", inline=False)
        embed.set_footer(text="🔥 Game Services • Thanks for playing!")

    await ctx.send(embed=embed)
    del active_group_wordbomb_games[ctx.channel.id]

@bot.command(name="c", aliases=["calc", "calculator"])
async def calculate(ctx, *, expression: str):
    """🧮 Calculator feature - Calculate math expressions"""
    try:
        # Replace common symbols with Python operators
        expression = expression.replace('x', '*').replace('X', '*').replace('÷', '/').replace('×', '*')

        # Remove spaces
        expression = expression.replace(' ', '')

        # Basic validation - only allow numbers, operators, and parentheses
        allowed_chars = set('0123456789+-*/.,()')
        if not all(c in allowed_chars for c in expression):
            await ctx.send("❌ Invalid characters in expression. Use only numbers and operators (+, -, *, /, x)")
            return

        # Evaluate the expression safely
        try:
            result = eval(expression)

            # Format result nicely
            if isinstance(result, float):
                if result.is_integer():
                    result = int(result)
                else:
                    result = round(result, 6)  # Round to 6 decimal places

            embed = discord.Embed(
                title="🧮 Calculator Result",
                color=0xFFC916,
                timestamp=datetime.utcnow()
            )
            embed.add_field(name="📝 Expression", value=f"`{expression}`", inline=False)
            embed.add_field(name="🎯 Result", value=f"**{result}**", inline=False)
            embed.add_field(name="💡 Usage", value="Try: `gs.c 4+11`, `gs.c 4/11`, `gs.c 4x11`, `gs.c (5+3)*2`", inline=False)
            embed.set_footer(text="🔥 Game Services • Calculator")

            await ctx.send(embed=embed)

        except ZeroDivisionError:
            embed = discord.Embed(
                title="❌ Calculation Error",
                description="Cannot divide by zero!",
                color=0xFFC916
            )
            embed.add_field(name="📝 Expression", value=f"`{expression}`", inline=False)
            embed.set_footer(text="🔥 Game Services • Calculator")
            await ctx.send(embed=embed)

        except Exception as e:
            embed = discord.Embed(
                title="❌ Calculation Error",
                description="Invalid mathematical expression!",
                color=0xFFC916
            )
            embed.add_field(name="📝 Expression", value=f"`{expression}`", inline=False)
            embed.add_field(name="💡 Tip", value="Make sure your expression is valid. Example: `gs.c 4+11`", inline=False)
            embed.set_footer(text="🔥 Game Services • Calculator")
            await ctx.send(embed=embed)

    except Exception as e:
        logger.error(f"Error in calculator command: {e}")
        await ctx.send("❌ An error occurred while calculating the expression.")

@bot.command(name="m", aliases=["messages", "msgs"])
async def show_messages(ctx, user: discord.Member = None):
    """📊 Show message statistics for a user"""
    target_user = user or ctx.author
    user_id = target_user.id

    if user_id not in user_message_counts:
        user_message_counts[user_id] = {'daily': 0, 'weekly': 0, 'monthly': 0, 'last_message': datetime.utcnow()}

    data = user_message_counts[user_id]

    embed = discord.Embed(title="📊 Message Statistics", color=0xFFC916, timestamp=datetime.utcnow())
    embed.set_thumbnail(url=target_user.display_avatar.url)

    embed.add_field(name="📅 Daily Messages", value=f"**{data['daily']}** messages 📝", inline=True)
    embed.add_field(name="📄 Weekly Messages", value=f"**{data['weekly']}** messages 📚", inline=True)
    embed.add_field(name="📚 Monthly Messages", value=f"**{data['monthly']}** messages 📖", inline=True)

    if data['last_message']:
        last_msg_time = data['last_message']
        time_ago = datetime.utcnow() - last_msg_time
        if time_ago.days > 0:
            last_msg_str = f"{time_ago.days} days ago 📅"
        elif time_ago.seconds > 3600:
            last_msg_str = f"{time_ago.seconds // 3600} hours ago ⏰"
        elif time_ago.seconds > 60:
            last_msg_str = f"{time_ago.seconds // 60} minutes ago ⏱️"
        else:
            last_msg_str = "Just now 🕐"

        embed.add_field(name="⏰ Last Message", value=last_msg_str, inline=True)

    embed.add_field(name="👤 User", value=f"{target_user.mention} 🎯", inline=False)
    embed.set_footer(text="🔥 Game Services • Message Tracking System")

    await ctx.send(embed=embed)

@bot.command(name="msgtop", aliases=["messageleaderboard", "msgleaderboard"])
async def message_leaderboard(ctx, period: str = "daily"):
    """🏆 Show top message senders"""
    if period.lower() not in ['daily', 'weekly', 'monthly']:
        embed = discord.Embed(
            title="❌ Invalid Period",
            description="Please specify: `daily`, `weekly`, or `monthly` 📅",
            color=0xFFC916
        )
        await ctx.send(embed=embed)
        return

    if not user_message_counts:
        embed = discord.Embed(
            title=f"📊 {period.title()} Message Leaderboard",
            description="No message data available yet. 📊",
            color=0xFFC916
        )
        await ctx.send(embed=embed)
        return

    # Sort by the specified period
    leaderboard = []
    for user_id, data in user_message_counts.items():
        count = data[period.lower()]
        if count > 0:
            leaderboard.append((user_id, count))

    leaderboard.sort(key=lambda x: x[1], reverse=True)
    leaderboard = leaderboard[:10]  # Top 10

    embed = discord.Embed(
        title=f"🏆 {period.title()} Message Leaderboard",
        description=f"Top 10 most active members ({period.lower()}) 💬",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )

    leaderboard_text = ""
    for i, (user_id, count) in enumerate(leaderboard, 1):
        user = bot.get_user(user_id)
        if user:
            medal = "🥇" if i == 1 else "🥈" if i == 2 else "🥉" if i == 3 else f"{i}."
            leaderboard_text += f"{medal} {user.mention}: **{count}** messages 📝\n"

    if leaderboard_text:
        embed.add_field(name="📋 Rankings", value=leaderboard_text, inline=False)
    else:
        embed.add_field(name="📋 Rankings", value="No active users found 😴", inline=False)

    embed.add_field(name="🔄 Refresh", value=f"Use `gs.msgtop {period}` to update 📊", inline=False)
    embed.set_footer(text="🔥 Game Services • Message Tracking System")
    await ctx.send(embed=embed)

# Moderation commands and views (kept from original code)
class ReportConfirmationView(discord.ui.View):
    def __init__(self, user, reporter, reason, report_channel, report_embed):
        super().__init__(timeout=300)
        self.user = user
        self.reporter = reporter
        self.reason = reason
        self.report_channel = report_channel
        self.report_embed = report_embed
        self.confirmed = None

    @discord.ui.button(label="Submit Report", style=discord.ButtonStyle.danger, emoji="🚨")
    async def submit_report(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user != self.reporter:
            await interaction.response.send_message("Only the reporter can submit this report.", ephemeral=True)
            return

        self.confirmed = True

        # Send to report channel with staff moderation view
        staff_view = StaffModerationView(self.user, self.reporter, self.reason)
        await self.report_channel.send(embed=self.report_embed, view=staff_view)

        # Confirmation to reporter
        confirm_embed = discord.Embed(
            title="✅ Report Submitted Successfully",
            description=f"Your report against {self.user.mention} has been sent to the moderation team.",
            color=0xFFC916,
            timestamp=datetime.utcnow()
        )
        confirm_embed.add_field(name="📋 Reason", value=self.reason, inline=False)
        confirm_embed.add_field(name="⏱️ Next Steps",
                               value="Our moderation team will review this report. Thank you for helping keep our community safe!",
                               inline=False)
        confirm_embed.set_footer(text=f"🔥 Game Services Report System • Report ID: {interaction.message.id}")

        await interaction.edit_original_response(embed=confirm_embed, view=None)
        self.stop()

    @discord.ui.button(label="Cancel Report", style=discord.ButtonStyle.secondary, emoji="❌")
    async def cancel_report(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user != self.reporter:
            await interaction.response.send_message("Only the reporter can cancel this report.", ephemeral=True)
            return

        self.confirmed = False
        cancel_embed = discord.Embed(
            title="❌ Report Cancelled",
            description="Your report has been cancelled and will not be sent to the moderation team.",
            color=0x808080
        )
        await interaction.edit_original_response(embed=cancel_embed, view=None)
        self.stop()

class StaffModerationView(discord.ui.View):
    def __init__(self, reported_user, reporter, reason):
        super().__init__(timeout=3600)  # 1 hour timeout
        self.reported_user = reported_user
        self.reporter = reporter
        self.reason = reason

    @discord.ui.button(label="Approve Report", style=discord.ButtonStyle.success, emoji="✅")
    async def approve_report(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.user.guild_permissions.kick_members:
            await interaction.response.send_message("You don't have permission to moderate reports.", ephemeral=True)
            return

        # Create moderation action view
        mod_view = QuickModerationView(self.reported_user, interaction.user, self.reason, self.reporter)

        embed = discord.Embed(
            title="✅ Report Approved - Choose Action",
            description=f"Report against {self.reported_user.mention} has been approved by {interaction.user.mention}",
            color=0xFFC916,
            timestamp=datetime.utcnow()
        )
        embed.add_field(name="📋 Original Reason", value=self.reason, inline=False)
        embed.add_field(name="👤 Reporter", value=self.reporter.mention, inline=True)
        embed.add_field(name="👮 Reviewing Staff", value=interaction.user.mention, inline=True)
        embed.set_footer(text="🔥 Game Services Moderation System")

        await interaction.response.edit_message(embed=embed, view=mod_view)

    @discord.ui.button(label="Deny Report", style=discord.ButtonStyle.danger, emoji="❌")
    async def deny_report(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.user.guild_permissions.kick_members:
            await interaction.response.send_message("You don't have permission to moderate reports.", ephemeral=True)
            return

        embed = discord.Embed(
            title="❌ Report Denied",
            description=f"Report against {self.reported_user.mention} has been denied by {interaction.user.mention}",
            color=0x808080,
            timestamp=datetime.utcnow()
        )
        embed.add_field(name="📋 Original Reason", value=self.reason, inline=False)
        embed.add_field(name="👤 Reporter", value=self.reporter.mention, inline=True)
        embed.add_field(name="👮 Reviewing Staff", value=interaction.user.mention, inline=True)
        embed.add_field(name="📝 Status", value="No action taken - Report deemed invalid", inline=False)
        embed.set_footer(text="🔥 Game Services Moderation System")

        await interaction.response.edit_message(embed=embed, view=None)

class QuickModerationView(discord.ui.View):
    def __init__(self, user, moderator, reason, reporter):
        super().__init__(timeout=1800)  # 30 minutes timeout
        self.user = user
        self.moderator = moderator
        self.reason = f"Report violation: {reason}"
        self.reporter = reporter

    @discord.ui.button(label="Warn", style=discord.ButtonStyle.secondary, emoji="⚠️")
    async def quick_warn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.execute_quick_action(interaction, "warn")

    @discord.ui.button(label="Mute 5m", style=discord.ButtonStyle.primary, emoji="🔇")
    async def quick_mute_5m(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.execute_quick_action(interaction, "mute", "5m")

    @discord.ui.button(label="Mute 10m", style=discord.ButtonStyle.primary, emoji="🔇")
    async def quick_mute_10m(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.execute_quick_action(interaction, "mute", "10m")

    @discord.ui.button(label="Mute 20m", style=discord.ButtonStyle.primary, emoji="🔇")
    async def quick_mute_20m(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.execute_quick_action(interaction, "mute", "20m")

    @discord.ui.button(label="Kick", style=discord.ButtonStyle.danger, emoji="👢")
    async def quick_kick(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.execute_quick_action(interaction, "kick")

    async def execute_quick_action(self, interaction, action_type, duration=None):
        try:
            if action_type == "warn":
                action_id = mod_db.add_moderation_action(
                    user_id=self.user.id,
                    moderator_id=self.moderator.id,
                    server_id=interaction.guild.id,
                    action_type="warn",
                    reason=self.reason
                )

            elif action_type == "mute":
                duration_minutes = parse_duration(duration)
                timeout_duration = timedelta(minutes=duration_minutes)
                await self.user.timeout(timeout_duration, reason=self.reason)

                action_id = mod_db.add_moderation_action(
                    user_id=self.user.id,
                    moderator_id=self.moderator.id,
                    server_id=interaction.guild.id,
                    action_type="mute",
                    reason=self.reason,
                    duration_minutes=duration_minutes
                )

            elif action_type == "kick":
                await interaction.guild.kick(self.user, reason=self.reason)
                action_id = mod_db.add_moderation_action(
                    user_id=self.user.id,
                    moderator_id=self.moderator.id,
                    server_id=interaction.guild.id,
                    action_type="kick",
                    reason=self.reason
                )

            # Send DM to user
            dm_success = await self.send_dm_notification(action_type, duration)

            # Create success embed
            if action_type == "warn": title = "⚠️ Warning Issued"
            elif action_type == "mute": title = f"🔇 User Muted for {duration}"
            elif action_type == "kick": title = "👢 User Kicked"

            embed = discord.Embed(
                title=f"{title} Successfully",
                color=0xFFC916,
                timestamp=datetime.utcnow()
            )
            embed.add_field(name="👤 User", value=f"{self.user.mention} ({self.user})", inline=False)
            embed.add_field(name="👮 Moderator", value=f"{self.moderator.mention}", inline=True)
            embed.add_field(name="📋 Reason", value=self.reason, inline=False)
            embed.add_field(name="🆔 Action ID", value=f"#{action_id}", inline=True)
            embed.add_field(name="💬 DM Status", value="✅ Sent" if dm_success else "❌ Failed", inline=True)
            embed.add_field(name="📊 Database", value="✅ Logged", inline=True)
            embed.add_field(name="👤 Original Reporter", value=self.reporter.mention, inline=True)
            embed.set_footer(text="🔥 Game Services Moderation System")

            await interaction.edit_original_response(embed=embed, view=None)

        except Exception as e:
            logger.error(f"Error executing quick action {action_type}: {e}")
            await interaction.response.send_message(f"Error executing {action_type}: {str(e)}", ephemeral=True)

    async def send_dm_notification(self, action_type, duration=None):
        """Send DM notification to the user and return success status"""
        try:
            if action_type == "warn":
                title = "⚠️ You Have Been Warned"
                description = "You have been warned in the server"
            elif action_type == "mute":
                title = "🔇 You Have Been Muted"
                description = "You have been muted from the server"
            elif action_type == "kick":
                title = "👢 You Have Been Kicked"
                description = "You have been kicked from the server"
            else:
                title = f"You have been {action_type}"
                description = f"You have been {action_type} from the server"

            embed = discord.Embed(
                title=title,
                description=description,
                color=0xFFC916,
                timestamp=datetime.utcnow()
            )
            embed.add_field(name="🏠 Server", value=f"{self.moderator.guild.name} (Roblox)", inline=True)
            embed.add_field(name="👤 Moderator", value=f"{self.moderator} (on study arc)", inline=True)
            if duration:
                embed.add_field(name="⏱️ Duration", value=duration, inline=True)
            embed.add_field(name="📋 Reason", value=self.reason, inline=False)
            embed.add_field(
                name="🚨 Appeal Process",
                value="If you believe this action was taken in error, you may appeal this decision in our appeals server:\n🔗 https://discord.gg/ahharETNNR",
                inline=False
            )
            embed.set_footer(text="🔥 Game Services Moderation System • Today at " + datetime.utcnow().strftime("%I:%M %p"))

            await self.user.send(embed=embed)
            return True
        except Exception as e:
            logger.error(f"Error sending DM to {self.user}: {e}")
            return False

class ConfirmationView(discord.ui.View):
    def __init__(self, action_type, user, moderator, reason, duration=None):
        super().__init__(timeout=60.0)
        self.action_type = action_type
        self.user = user
        self.moderator = moderator
        self.reason = reason
        self.duration = duration
        self.confirmed = None

    @discord.ui.button(label="Confirm", style=discord.ButtonStyle.danger, emoji="✅")
    async def confirm_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user != self.moderator:
            await interaction.response.send_message("Only the moderator can confirm this action.", ephemeral=True)
            return

        self.confirmed = True

        try:
            # Defer the interaction to prevent timeout
            await interaction.response.defer()
            
            # Execute the moderation action
            if self.action_type == "warn":
                await self.execute_warn(interaction)
            elif self.action_type == "mute":
                await self.execute_mute(interaction)
            elif self.action_type == "ban":
                await self.execute_ban(interaction)
            elif self.action_type == "kick":
                await self.execute_kick(interaction)

        except Exception as e:
            try:
                if not interaction.response.is_done():
                    await interaction.response.send_message(f"Error executing {self.action_type}: {e}", ephemeral=True)
                else:
                    await interaction.followup.send(f"Error executing {self.action_type}: {e}", ephemeral=True)
            except:
                pass
            logger.error(f"Error executing {self.action_type}: {e}")

        self.stop()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary, emoji="❌")
    async def cancel_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user != self.moderator:
            await interaction.response.send_message("Only the moderator can cancel this action.", ephemeral=True)
            return

        self.confirmed = False
        embed = discord.Embed(
            title="Action Cancelled",
            description=f"{self.action_type.title()} action cancelled.",
            color=0x808080
        )
        try:
            await interaction.response.edit_message(embed=embed, view=None)
        except:
            try:
                await interaction.edit_original_response(embed=embed, view=None)
            except:
                await interaction.followup.send(embed=embed, ephemeral=True)
        self.stop()

    async def execute_warn(self, interaction):
        # Store in database
        action_id = mod_db.add_moderation_action(
            user_id=self.user.id,
            moderator_id=self.moderator.id,
            server_id=interaction.guild.id,
            action_type="warn",
            reason=self.reason
        )

        # DM the user
        dm_success = await self.send_dm_notification("warned")

        # Create success embed
        embed = discord.Embed(
            title="⚠️ Warning Issued Successfully",
            color=0xFFC916,
            timestamp=datetime.utcnow()
        )
        embed.add_field(name="👤 User", value=f"{self.user.mention} ({self.user})", inline=False)
        embed.add_field(name="👮 Moderator", value=f"{self.moderator.mention}", inline=True)
        embed.add_field(name="📋 Reason", value=self.reason, inline=False)
        embed.add_field(name="🆔 Action ID", value=f"#{action_id}", inline=True)
        embed.add_field(name="💬 DM Status", value="✅ Sent" if dm_success else "❌ Failed", inline=True)
        embed.add_field(name="📊 Database", value="✅ Logged", inline=True)
        embed.set_footer(text=f"🔥 Game Services Moderation System")

        try:
            await interaction.edit_original_response(embed=embed, view=None)
        except:
            await interaction.followup.send(embed=embed)

    async def execute_mute(self, interaction):
        # Get timeout duration
        duration_minutes = None
        if self.duration:
            if self.duration.lower() == "permanent":
                timeout_duration = timedelta(days=28)  # Discord max
                duration_minutes = 28 * 24 * 60
            else:
                # Parse duration (e.g., "1h", "30m", "2d")
                duration_minutes = parse_duration(self.duration)
                timeout_duration = timedelta(minutes=duration_minutes)
        else:
            timeout_duration = timedelta(hours=1)  # Default 1 hour
            duration_minutes = 60

        # Apply Discord timeout
        await self.user.timeout(timeout_duration, reason=self.reason)

        # Store in database
        action_id = mod_db.add_moderation_action(
            user_id=self.user.id,
            moderator_id=self.moderator.id,
            server_id=interaction.guild.id,
            action_type="mute",
            reason=self.reason,
            duration_minutes=duration_minutes
        )

        # DM the user
        dm_success = await self.send_dm_notification("muted", format_duration(duration_minutes))

        # Create success embed
        duration_text = format_duration(duration_minutes) if duration_minutes else "1 hour"
        embed = discord.Embed(
            title="🔇 User Muted Successfully",
            color=0xFFC916,
            timestamp=datetime.utcnow()
        )
        embed.add_field(name="👤 User", value=f"{self.user.mention} ({self.user})", inline=False)
        embed.add_field(name="👮 Moderator", value=f"{self.moderator.mention}", inline=True)
        embed.add_field(name="⏱️ Duration", value=duration_text, inline=True)
        embed.add_field(name="📋 Reason", value=self.reason, inline=False)
        embed.add_field(name="🆔 Action ID", value=f"#{action_id}", inline=True)
        embed.add_field(name="💬 DM Status", value="✅ Sent" if dm_success else "❌ Failed", inline=True)
        embed.add_field(name="📊 Database", value="✅ Logged", inline=True)
        embed.set_footer(text=f"🔥 Game Services Moderation System")

        await interaction.edit_original_response(embed=embed, view=None)

    async def execute_ban(self, interaction):
        # Store in database first
        duration_minutes = None
        if self.duration and self.duration.lower() != "permanent":
            duration_minutes = parse_duration(self.duration)

        action_id = mod_db.add_moderation_action(
            user_id=self.user.id,
            moderator_id=self.moderator.id,
            server_id=interaction.guild.id,
            action_type="ban",
            reason=self.reason,
            duration_minutes=duration_minutes
        )

        # DM the user before banning
        dm_success = await self.send_dm_notification("banned", format_duration(duration_minutes) if duration_minutes else "Permanent")

        # Execute ban
        await interaction.guild.ban(self.user, reason=self.reason, delete_message_days=1)

        # Create success embed
        duration_text = format_duration(duration_minutes) if duration_minutes else "Permanent"
        embed = discord.Embed(
            title="🔨 User Banned Successfully",
            color=0xFFC916,
            timestamp=datetime.utcnow()
        )
        embed.add_field(name="👤 User", value=f"{self.user.mention} ({self.user})", inline=False)
        embed.add_field(name="👮 Moderator", value=f"{self.moderator.mention}", inline=True)
        embed.add_field(name="⏱️ Duration", value=duration_text, inline=True)
        embed.add_field(name="📋 Reason", value=self.reason, inline=False)
        embed.add_field(name="🆔 Action ID", value=f"#{action_id}", inline=True)
        embed.add_field(name="💬 DM Status", value="✅ Sent" if dm_success else "❌ Failed", inline=True)
        embed.add_field(name="📊 Database", value="✅ Logged", inline=True)
        embed.set_footer(text=f"🔥 Game Services Moderation System")

        await interaction.edit_original_response(embed=embed, view=None)

    async def execute_kick(self, interaction):
        # Store in database
        action_id = mod_db.add_moderation_action(
            user_id=self.user.id,
            moderator_id=self.moderator.id,
            server_id=interaction.guild.id,
            action_type="kick",
            reason=self.reason
        )

        # DM the user before kicking
        dm_success = await self.send_dm_notification("kicked")

        # Execute kick
        await interaction.guild.kick(self.user, reason=self.reason)

        # Create success embed
        embed = discord.Embed(
            title="👢 User Kicked Successfully",
            color=0xFFC916,
            timestamp=datetime.utcnow()
        )
        embed.add_field(name="👤 User", value=f"{self.user.mention} ({self.user})", inline=False)
        embed.add_field(name="👮 Moderator", value=f"{self.moderator.mention}", inline=True)
        embed.add_field(name="📋 Reason", value=self.reason, inline=False)
        embed.add_field(name="🆔 Action ID", value=f"#{action_id}", inline=True)
        embed.add_field(name="💬 DM Status", value="✅ Sent" if dm_success else "❌ Failed", inline=True)
        embed.add_field(name="📊 Database", value="✅ Logged", inline=True)
        embed.set_footer(text=f"🔥 Game Services Moderation System")

        await interaction.edit_original_response(embed=embed, view=None)

    async def send_dm_notification(self, action_type, duration=None):
        """Send DM notification to the user and return success status"""
        try:
            # Create the title based on action type
            if action_type == "banned":
                title = "❌ You Have Been Banned"
                description = "You have been banned from the server"
            elif action_type == "muted":
                title = "🔇 You Have Been Muted"
                description = "You have been muted from the server"
            elif action_type == "warned":
                title = "⚠️ You Have Been Warned"
                description = "You have been warned in the server"
            elif action_type == "kicked":
                title = "👢 You Have Been Kicked"
                description = "You have been kicked from the server"
            else:
                title = f"You have been {action_type}"
                description = f"You have been {action_type} from the server"

            embed = discord.Embed(
                title=title,
                description=description,
                color=0xFFC916,
                timestamp=datetime.utcnow()
            )
            embed.add_field(name="🏠 Server", value=f"{self.moderator.guild.name} (Roblox)", inline=True)
            embed.add_field(name="👤 Moderator", value=f"{self.moderator} (on study arc)", inline=True)
            if duration:
                embed.add_field(name="⏱️ Duration", value=duration, inline=True)
            embed.add_field(name="📋 Reason", value=self.reason, inline=False)
            embed.add_field(
                name="🚨 Appeal Process",
                value="If you believe this action was taken in error, you may appeal this decision in our appeals server:\n🔗 https://discord.gg/ahharETNNR",
                inline=False
            )
            embed.set_footer(text="🔥 Game Services Moderation System • Today at " + datetime.utcnow().strftime("%I:%M %p"))

            await self.user.send(embed=embed)
            return True
        except discord.Forbidden:
            logger.info(f"Could not DM {self.user} - DMs disabled")
            return False
        except Exception as e:
            logger.error(f"Error sending DM to {self.user}: {e}")
            return False

# Utility functions
def parse_duration(duration_str):
    """Parse duration string like '1h', '30m', '2d' into minutes"""
    if not duration_str:
        return None

    duration_str = duration_str.lower().strip()
    if duration_str == "permanent":
        return None

    # Extract number and unit
    match = re.match(r'(\d+)([mhd])', duration_str)
    if not match:
        return 60  # Default 1 hour

    number, unit = match.groups()
    number = int(number)

    if unit == 'm':
        return number
    elif unit == 'h':
        return number * 60
    elif unit == 'd':
        return number * 24 * 60

    return 60

def format_duration(minutes):
    """Format minutes into readable duration"""
    if not minutes:
        return "Permanent"

    if minutes < 60:
        return f"{minutes} minute{'s' if minutes != 1 else ''}"
    elif minutes < 1440:  # Less than a day
        hours = minutes // 60
        remaining_minutes = minutes % 60
        if remaining_minutes:
            return f"{hours} hour{'s' if hours != 1 else ''} {remaining_minutes} minute{'s' if remaining_minutes != 1 else ''}"
        else:
            return f"{hours} hour{'s' if hours != 1 else ''}"
    else:  # Days
        days = minutes // 1440
        remaining_hours = (minutes % 1440) // 60
        if remaining_hours:
            return f"{days} day{'s' if days != 1 else ''} {remaining_hours} hour{'s' if remaining_hours != 1 else ''}"
        else:
            return f"{days} day{'s' if days != 1 else ''}"

# Moderation commands
@bot.command(name="gs.warn", aliases=["warn"])
async def warn_user(ctx, user: discord.Member, *, reason="No reason provided"):
    """Warn a user with 2-step confirmation"""
    if not ctx.author.guild_permissions.kick_members:
        await ctx.send("You don't have permission to warn users.")
        return

    if user.top_role >= ctx.author.top_role and ctx.author != ctx.guild.owner:
        await ctx.send("You cannot warn users with equal or higher roles.")
        return

    # Create confirmation embed
    embed = discord.Embed(
        title="⚠️ Confirm Warning",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.add_field(name="User", value=f"{user.mention} ({user})", inline=False)
    embed.add_field(name="Moderator", value=f"{ctx.author.mention}", inline=True)
    embed.add_field(name="Reason", value=reason, inline=False)
    embed.set_footer(text="🔥 Click Confirm to proceed or Cancel to abort")

    view = ConfirmationView("warn", user, ctx.author, reason)
    await ctx.send(embed=embed, view=view)

@bot.command(name="gs.mute", aliases=["mute"])
async def mute_user(ctx, user: discord.Member, duration="1h", *, reason="No reason provided"):
    """Mute a user with 2-step confirmation"""
    if not ctx.author.guild_permissions.moderate_members:
        await ctx.send("You don't have permission to mute users.")
        return

    if user.top_role >= ctx.author.top_role and ctx.author != ctx.guild.owner:
        await ctx.send("You cannot mute users with equal or higher roles.")
        return

    # Create confirmation embed
    embed = discord.Embed(
        title="🔇 Confirm Mute",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.add_field(name="User", value=f"{user.mention} ({user})", inline=False)
    embed.add_field(name="Moderator", value=f"{ctx.author.mention}", inline=True)
    embed.add_field(name="Duration", value=duration, inline=True)
    embed.add_field(name="Reason", value=reason, inline=False)
    embed.set_footer(text="🔥 Click Confirm to proceed or Cancel to abort")

    view = ConfirmationView("mute", user, ctx.author, reason, duration)
    await ctx.send(embed=embed, view=view)

@bot.command(name="gs.ban", aliases=["ban"])
async def ban_user(ctx, user: discord.Member, duration="permanent", *, reason="No reason provided"):
    """Ban a user with 2-step confirmation"""
    if not ctx.author.guild_permissions.ban_members:
        await ctx.send("You don't have permission to ban users.")
        return

    if user.top_role >= ctx.author.top_role and ctx.author != ctx.guild.owner:
        await ctx.send("You cannot ban users with equal or higher roles.")
        return

    # Create confirmation embed
    embed = discord.Embed(
        title="🔨 Confirm Ban",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.add_field(name="User", value=f"{user.mention} ({user})", inline=False)
    embed.add_field(name="Moderator", value=f"{ctx.author.mention}", inline=True)
    embed.add_field(name="Duration", value=duration, inline=True)
    embed.add_field(name="Reason", value=reason, inline=False)
    embed.set_footer(text="🔥 Click Confirm to proceed or Cancel to abort")

    view = ConfirmationView("ban", user, ctx.author, reason, duration)
    await ctx.send(embed=embed, view=view)

@bot.command(name="gs.kick", aliases=["kick"])
async def kick_user(ctx, user: discord.Member, *, reason="No reason provided"):
    """Kick a user with 2-step confirmation"""
    if not ctx.author.guild_permissions.kick_members:
        await ctx.send("You don't have permission to kick users.")
        return

    if user.top_role >= ctx.author.top_role and ctx.author != ctx.guild.owner:
        await ctx.send("You cannot kick users with equal or higher roles.")
        return

    # Create confirmation embed
    embed = discord.Embed(
        title="👢 Confirm Kick",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.add_field(name="User", value=f"{user.mention} ({user})", inline=False)
    embed.add_field(name="Moderator", value=f"{ctx.author.mention}", inline=True)
    embed.add_field(name="Reason", value=reason, inline=False)
    embed.set_footer(text="🔥 Click Confirm to proceed or Cancel to abort")

    view = ConfirmationView("kick", user, ctx.author, reason)
    await ctx.send(embed=embed, view=view)

@bot.command(name="gs.unmute", aliases=["unmute"])
async def unmute_user(ctx, user: discord.Member, *, reason="No reason provided"):
    """Unmute a user"""
    if not ctx.author.guild_permissions.moderate_members:
        await ctx.send("You don't have permission to unmute users.")
        return

    try:
        if not user.is_timed_out():
            await ctx.send(f"{user.mention} is not currently muted.")
            return

        # Remove timeout
        await user.timeout(None, reason=f"Unmuted by {ctx.author}: {reason}")

        # Create success embed
        embed = discord.Embed(
            title="🔊 User Unmuted",
            color=0xFFC916,
            timestamp=datetime.utcnow()
        )
        embed.add_field(name="🏠 Server", value=f"{ctx.guild.name}", inline=True)
        embed.add_field(name="👤 Moderator", value=f"{ctx.author} (on study arc)", inline=True)
        embed.add_field(name="📋 Reason", value=reason, inline=False)
        embed.add_field(
            name="🚨 Appeal Process",
            value="If you believe this action was taken in error, you may appeal this decision in our appeals server:",
            inline=False
        )
        embed.set_footer(text="🔥 Game Services Moderation System • Today at " + datetime.utcnow().strftime("%I:%M %p"))

        await ctx.send(embed=embed)

        # DM the user
        try:
            dm_embed = discord.Embed(
                title="🔊 You Have Been Unmuted",
                description="You have been unmuted from the server",
                color=0xFFC916,
                timestamp=datetime.utcnow()
            )
            dm_embed.add_field(name="🏠 Server", value=f"{ctx.guild.name}", inline=True)
            dm_embed.add_field(name="👤 Moderator", value=f"{ctx.author} (on study arc)", inline=True)
            dm_embed.add_field(name="📋 Reason", value=reason, inline=False)
            dm_embed.add_field(
                name="🚨 Appeal Process",
                value="If you believe this action was taken in error, you may appeal this decision in our appeals server:\n🔗 https://discord.gg/ahharETNNR",
                inline=False
            )
            dm_embed.set_footer(text="🔥 Game Services Moderation System")

            await user.send(embed=dm_embed)
        except discord.Forbidden:
            logger.info(f"Could not DM {user} - DMs disabled")

    except Exception as e:
        logger.error(f"Error unmuting user: {e}")
        await ctx.send(f"Error unmuting {user.mention}: {str(e)}")

@bot.command(name="gs.removewarn", aliases=["removewarn", "unwarn"])
async def remove_warn(ctx, action_id: int, *, removal_reason="No reason provided"):
    """Remove a moderation action"""
    if not ctx.author.guild_permissions.kick_members:
        await ctx.send("You don't have permission to remove moderation actions.")
        return

    # Remove from database
    removed_action = mod_db.remove_moderation_action(action_id, ctx.author.id, removal_reason)

    if not removed_action:
        await ctx.send("No active moderation action found with that ID.")
        return

    embed = discord.Embed(
        title="✅ Moderation Action Removed Successfully",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.add_field(name="🆔 Action ID", value=f"#{action_id}", inline=True)
    embed.add_field(name="🏷️ Original Action", value=removed_action['action_type'].title(), inline=True)
    embed.add_field(name="👤 Target User", value=f"<@{removed_action['user_id']}>", inline=True)
    embed.add_field(name="👮 Original Moderator", value=f"<@{removed_action['moderator_id']}>", inline=True)
    embed.add_field(name="🗑️ Removed By", value=f"{ctx.author.mention}", inline=True)
    embed.add_field(name="📊 Database", value="✅ Updated", inline=True)
    embed.add_field(name="📝 Removal Reason", value=removal_reason, inline=False)
    embed.add_field(name="📋 Original Reason", value=removed_action['reason'], inline=False)
    embed.set_footer(text="🔥 Game Services Moderation System")

    await ctx.send(embed=embed)

    # If it was a mute, remove the timeout
    if removed_action['action_type'] == 'mute':
        try:
            user = ctx.guild.get_member(removed_action['user_id'])
            if user and user.is_timed_out():
                await user.timeout(None, reason=f"Mute removed by {ctx.author}")
        except Exception as e:
            logger.error(f"Error removing timeout: {e}")

@bot.command(name="gs.warns", aliases=["warns"])
async def user_warns(ctx, user: discord.Member = None):
    """Show warning history for a user"""
    if not user:
        user = ctx.author

    records = mod_db.get_user_record(user.id, ctx.guild.id)
    warn_records = [r for r in records if r['action_type'] == 'warn']

    if not warn_records:
        embed = discord.Embed(
            title="📋 No Warning History",
            description=f"{user.mention} has no warning history.",
            color=0xFFC916
        )
        embed.set_footer(text="🔥 Game Services Moderation System")
        await ctx.send(embed=embed)
        return

    embed = discord.Embed(
        title=f"⚠️ Warning History for {user.display_name}",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.set_thumbnail(url=user.display_avatar.url)

    recent_warns = []
    for record in warn_records[:10]:
        created_at = record['created_at'].strftime('%m/%d/%Y %H:%M')
        moderator_id = record['moderator_id']
        reason = record['reason'][:50] + "..." if len(record['reason']) > 50 else record['reason']
        status = "❌ Removed" if not record['is_active'] else "✅ Active"

        recent_warns.append(
            f"**#{record['id']}** Warning - {created_at}\n"
            f"By: <@{moderator_id}> | {status}\n"
            f"Reason: {reason}\n"
        )

    if recent_warns:
        embed.add_field(name="📝 Recent Warnings",
                       value="\n".join(recent_warns),
                       inline=False)

    embed.set_footer(text="🔥 Game Services Moderation System")
    await ctx.send(embed=embed)

@bot.command(name="gs.mutes", aliases=["mutes"])
async def user_mutes(ctx, user: discord.Member = None):
    """Show mute history for a user"""
    if not user:
        user = ctx.author

    records = mod_db.get_user_record(user.id, ctx.guild.id)
    mute_records = [r for r in records if r['action_type'] == 'mute']

    if not mute_records:
        embed = discord.Embed(
            title="📋 No Mute History",
            description=f"{user.mention} has no mute history.",
            color=0xFFC916
        )
        embed.set_footer(text="🔥 Game Services Moderation System")
        await ctx.send(embed=embed)
        return

    embed = discord.Embed(
        title=f"🔇 Mute History for {user.display_name}",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.set_thumbnail(url=user.display_avatar.url)

    recent_mutes = []
    for record in mute_records[:10]:
        created_at = record['created_at'].strftime('%m/%d/%Y %H:%M')
        moderator_id = record['moderator_id']
        reason = record['reason'][:50] + "..." if len(record['reason']) > 50 else record['reason']
        status = "❌ Removed" if not record['is_active'] else "✅ Active"

        recent_mutes.append(
            f"**#{record['id']}** Mute - {created_at}\n"
            f"By: <@{moderator_id}> | {status}\n"
            f"Reason: {reason}\n"
        )

    if recent_mutes:
        embed.add_field(name="📝 Recent Mutes",
                       value="\n".join(recent_mutes),
                       inline=False)

    embed.set_footer(text="🔥 Game Services Moderation System")
    await ctx.send(embed=embed)

@bot.command(name="gs.bans", aliases=["bans"])
async def user_bans(ctx, user: discord.Member = None):
    """Show ban history for a user"""
    if not user:
        user = ctx.author

    records = mod_db.get_user_record(user.id, ctx.guild.id)
    ban_records = [r for r in records if r['action_type'] == 'ban']

    if not ban_records:
        embed = discord.Embed(
            title="📋 No Ban History",
            description=f"{user.mention} has no ban history.",
            color=0xFFC916
        )
        embed.set_footer(text="🔥 Game Services Moderation System")
        await ctx.send(embed=embed)
        return

    embed = discord.Embed(
        title=f"🔨 Ban History for {user.display_name}",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.set_thumbnail(url=user.display_avatar.url)

    recent_bans = []
    for record in ban_records[:10]:
        created_at = record['created_at'].strftime('%m/%d/%Y %H:%M')
        moderator_id = record['moderator_id']
        reason = record['reason'][:50] + "..." if len(record['reason']) > 50 else record['reason']
        status = "❌ Removed" if not record['is_active'] else "✅ Active"

        recent_bans.append(
            f"**#{record['id']}** Ban - {created_at}\n"
            f"By: <@{moderator_id}> | {status}\n"
            f"Reason: {reason}\n"
        )

    if recent_bans:
        embed.add_field(name="📝 Recent Bans",
                       value="\n".join(recent_bans),
                       inline=False)

    embed.set_footer(text="🔥 Moderation System")
    await ctx.send(embed=embed)

@bot.command(name="gs.kicks", aliases=["kicks"])
async def user_kicks(ctx, user: discord.Member = None):
    """Show kick history for a user"""
    if not user:
        user = ctx.author

    records = mod_db.get_user_record(user.id, ctx.guild.id)
    kick_records = [r for r in records if r['action_type'] == 'kick']

    if not kick_records:
        embed = discord.Embed(
            title="📋 No Kick History",
            description=f"{user.mention} has no kick history.",
            color=0x00FF00
        )
        embed.set_footer(text="🔥 Game Services Moderation System")
        await ctx.send(embed=embed)
        return

    embed = discord.Embed(
        title=f"👢 Kick History for {user.display_name}",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.set_thumbnail(url=user.display_avatar.url)

    recent_kicks = []
    for record in kick_records[:10]:
        created_at = record['created_at'].strftime('%m/%d/%Y %H:%M')
        moderator_id = record['moderator_id']
        reason = record['reason'][:50] + "..." if len(record['reason']) > 50 else record['reason']

        recent_kicks.append(
            f"**#{record['id']}** Kick - {created_at}\n"
            f"By: <@{moderator_id}>\n"
            f"Reason: {reason}\n"
        )

    if recent_kicks:
        embed.add_field(name="📝 Recent Kicks",
                       value="\n".join(recent_kicks),
                       inline=False)

    embed.set_footer(text="🔥 Game Services Moderation System")
    await ctx.send(embed=embed)

@bot.command(name="gs.history", aliases=["history"])
async def user_full_history(ctx, user: discord.Member = None):
    """Show complete moderation history for a user"""
    if not user:
        user = ctx.author

    # Get user's record
    records = mod_db.get_user_record(user.id, ctx.guild.id)

    if not records:
        embed = discord.Embed(
            title="📋 Clean Record",
            description=f"{user.mention} has no moderation history.",
            color=0xFFC916
        )
        embed.set_footer(text="🔥 Game Services Moderation System")
        await ctx.send(embed=embed)
        return

    embed = discord.Embed(
        title=f"📋 Complete Moderation History for {user.display_name}",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.set_thumbnail(url=user.display_avatar.url)

    # Count actions
    warns = sum(1 for r in records if r['action_type'] == 'warn')
    mutes = sum(1 for r in records if r['action_type'] == 'mute')
    bans = sum(1 for r in records if r['action_type'] == 'ban')
    kicks = sum(1 for r in records if r['action_type'] == 'kick')

    embed.add_field(name="📊 Summary",
                   value=f"Warnings: {warns}\nMutes: {mutes}\nBans: {bans}\nKicks: {kicks}",
                   inline=True)

    # Show recent actions (last 5)
    recent_actions = []
    for record in records[:5]:
        action_type = record['action_type'].title()
        created_at = record['created_at'].strftime('%m/%d/%Y %H:%M')
        moderator_id = record['moderator_id']
        reason = record['reason'][:50] + "..." if len(record['reason']) > 50 else record['reason']
        status = "❌ Removed" if not record['is_active'] else "✅ Active"

        recent_actions.append(
            f"**#{record['id']}** {action_type} - {created_at}\n"
            f"By: <@{moderator_id}> | {status}\n"
            f"Reason: {reason}\n"
        )

    if recent_actions:
        embed.add_field(name="📝 Recent Actions",
                       value="\n".join(recent_actions),
                       inline=False)

    embed.set_footer(text="🔥 Game Services Moderation System")
    await ctx.send(embed=embed)

@bot.command(name="gs.report", aliases=["report"])
async def report_user(ctx, user: discord.Member, *, reason="No reason provided"):
    """Report a user to moderators"""
    # Prevent self-reporting
    if user == ctx.author:
        await ctx.send("❌ You cannot report yourself.")
        return

    # Prevent reporting bots
    if user.bot:
        await ctx.send("❌ You cannot report bots.")
        return

    # Get the report channel
    report_channel = bot.get_channel(REPORT_CHANNEL_ID)
    if not report_channel:
        await ctx.send("❌ Report channel not found. Please contact an administrator.")
        return

    # Create report embed
    report_embed = discord.Embed(
        title="🚨 User Report Alert",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    report_embed.add_field(name="🎯 Reported User", value=f"{user.mention} ({user})\nID: {user.id}", inline=False)
    report_embed.add_field(name="👤 Reporter", value=f"{ctx.author.mention} ({ctx.author})\nID: {ctx.author.id}", inline=False)
    report_embed.add_field(name="📍 Channel", value=f"{ctx.channel.mention} ({ctx.channel.name})", inline=True)
    report_embed.add_field(name="🏠 Server", value=f"{ctx.guild.name}", inline=True)
    report_embed.add_field(name="📋 Reason", value=reason, inline=False)

    # Add user info
    now = datetime.utcnow().replace(tzinfo=user.created_at.tzinfo)
    account_age = (now - user.created_at).days
    server_join = (now - user.joined_at).days if user.joined_at else "Unknown"
    report_embed.add_field(name="📊 User Info",
                          value=f"Account Age: {account_age} days\nServer Member: {server_join} days",
                          inline=True)

    report_embed.set_thumbnail(url=user.display_avatar.url)
    report_embed.set_footer(text=f"🔥 Game Services Report System • Report ID: {ctx.message.id}")

    # Create confirmation embed with warning
    confirm_embed = discord.Embed(
        title="🚨 Confirm Report Submission",
        description=f"You are about to report {user.mention} to the moderation team.",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    confirm_embed.add_field(name="📋 Reason", value=reason, inline=False)
    confirm_embed.add_field(name="⚠️ **WARNING**",
                           value="**FALSE REPORTS WILL GET YOU MUTED**\nOnly submit this report if you have a legitimate concern.",
                           inline=False)
    confirm_embed.add_field(name="❓ Are you sure?",
                           value="Click Submit Report to send this to staff, or Cancel to dismiss.",
                           inline=False)
    confirm_embed.set_footer(text="🔥 Game Services Report System")

    # Create view with confirmation buttons
    view = ReportConfirmationView(user, ctx.author, reason, report_channel, report_embed)
    await ctx.send(embed=confirm_embed, view=view)

# Invite tracking commands
@bot.command(name="invites", aliases=["inv", "gs.invites"])
async def show_invites(ctx, user: discord.Member = None):
    """Show invite statistics for a user"""
    target_user = user or ctx.author
    user_id = target_user.id

    if user_id not in user_invites:
        user_invites[user_id] = {'invites': 0, 'fake': 0, 'rejoins': 0, 'bonus': 0}

    data = user_invites[user_id]
    total = data['invites'] + data['bonus'] - data['fake'] - data['rejoins']

    embed = discord.Embed(
        title="📊 Invite Statistics",
        description=f"Invite data for {target_user.mention}",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )

    embed.add_field(name="✅ Valid Invites", value=str(data['invites']), inline=True)
    embed.add_field(name="🚫 Fake Invites", value=str(data['fake']), inline=True)
    embed.add_field(name="🔄 Rejoins", value=str(data['rejoins']), inline=True)
    embed.add_field(name="🎁 Bonus Invites", value=str(data['bonus']), inline=True)
    embed.add_field(name="📈 Total Score", value=str(total), inline=True)
    embed.add_field(name="👤 User", value=f"{target_user} ({target_user.id})", inline=False)

    embed.set_thumbnail(url=target_user.display_avatar.url)
    embed.set_footer(text="🔥 Game Services Invite System")

    await ctx.send(embed=embed)

@bot.command(name="addinvite", aliases=["addinv"])
async def add_invite(ctx, user: discord.Member, amount: int = 1):
    """Add bonus invites to a user (Moderators only)"""
    if not ctx.author.guild_permissions.kick_members:
        await ctx.send("❌ You don't have permission to manage invites.")
        return

    if user.id not in user_invites:
        user_invites[user.id] = {'invites': 0, 'fake': 0, 'rejoins': 0, 'bonus': 0}

    user_invites[user.id]['bonus'] += amount

    embed = discord.Embed(
        title="✅ Bonus Invites Added",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.add_field(name="👤 User", value=user.mention, inline=True)
    embed.add_field(name="🎁 Added", value=f"+{amount} bonus invites", inline=True)
    embed.add_field(name="👮 Moderator", value=ctx.author.mention, inline=True)
    embed.add_field(name="📊 New Bonus Total", value=str(user_invites[user.id]['bonus']), inline=False)
    embed.set_footer(text="🔥 Game Services Invite System")

    await ctx.send(embed=embed)

@bot.command(name="removeinvite", aliases=["reminv"])
async def remove_invite(ctx, user: discord.Member, amount: int = 1):
    """Remove bonus invites from a user (Moderators only)"""
    if not ctx.author.guild_permissions.kick_members:
        await ctx.send("❌ You don't have permission to manage invites.")
        return

    if user.id not in user_invites:
        user_invites[user.id] = {'invites': 0, 'fake': 0, 'rejoins': 0, 'bonus': 0}

    user_invites[user.id]['bonus'] = max(0, user_invites[user.id]['bonus'] - amount)

    embed = discord.Embed(
        title="➖ Bonus Invites Removed",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.add_field(name="👤 User", value=user.mention, inline=True)
    embed.add_field(name="🔻 Removed", value=f"-{amount} bonus invites", inline=True)
    embed.add_field(name="👮 Moderator", value=ctx.author.mention, inline=True)
    embed.add_field(name="📊 New Bonus Total", value=str(user_invites[user.id]['bonus']), inline=False)
    embed.set_footer(text="🔥 Game Services Invite System")

    await ctx.send(embed=embed)

@bot.command(name="invtop", aliases=["inviteleaderboard"])
async def invite_leaderboard(ctx):
    """Show top inviters"""
    if not user_invites:
        embed = discord.Embed(
            title="📊 Invite Leaderboard",
            description="No invite data available yet.",
            color=0xFFC916
        )
        await ctx.send(embed=embed)
        return

    # Calculate total scores and sort
    leaderboard = []
    for user_id, data in user_invites.items():
        total = data['invites'] + data['bonus'] - data['fake'] - data['rejoins']
        leaderboard.append((user_id, total, data))

    leaderboard.sort(key=lambda x: x[1], reverse=True)
    leaderboard = leaderboard[:10]  # Top 10

    embed = discord.Embed(
        title="🏆 Invite Leaderboard",
        description="Top 10 inviters in the server",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )

    for i, (user_id, total, data) in enumerate(leaderboard, 1):
        user = bot.get_user(user_id)
        user_name = user.display_name if user else f"User {user_id}"

        medal = "🥇" if i == 1 else "🥈" if i == 2 else "🥉" if i == 3 else f"{i}."

        embed.add_field(
            name=f"{medal} {user_name}",
            value=f"**{total}** total invites\n✅ {data['invites']} • 🚫 {data['fake']} • 🔄 {data['rejoins']} • 🎁 {data['bonus']}",
            inline=False
        )

    embed.set_footer(text="🔥 Game Services Invite System")
    await ctx.send(embed=embed)

# Message tracking commands

class DiscordBot:
    def __init__(self):
        self.bot = bot

    async def start(self, token):
        await self.bot.start(token)

    async def close(self):
        await self.bot.close()