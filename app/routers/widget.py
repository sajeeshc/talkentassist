from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, PlainTextResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.services.bot_service import get_bot
from app.config import get_settings

router = APIRouter(tags=["Widget"])


@router.get("/widget/{bot_id}")
async def get_widget_config(bot_id: str, db: AsyncSession = Depends(get_db)):
    """Return bot's widget configuration (public endpoint)."""
    bot = await get_bot(db, bot_id)
    return {
        "bot_id": bot.id,
        "name": bot.name,
        "widget_config": bot.widget_config,
    }


@router.get("/widget/{bot_id}/embed", response_class=HTMLResponse)
async def get_embed_code(bot_id: str, request: Request):
    """Return the embed script tag for the widget."""
    base_url = str(request.base_url).rstrip("/")
    return f"""
<!-- Talkent Assist Widget -->
<script>
  window.CHATBOT_CONFIG = {{ botId: "{bot_id}", apiUrl: "{base_url}" }};
</script>
<script src="{base_url}/static/chatbot-widget.js" defer></script>
"""


@router.get("/widget/{bot_id}/wordpress", response_class=PlainTextResponse)
async def get_wordpress_plugin(bot_id: str, request: Request):
    """Generate a downloadable WordPress plugin PHP file."""
    base_url = str(request.base_url).rstrip("/")
    settings = get_settings()
    return f"""<?php
/**
 * Plugin Name: {settings.app_name} Chatbot
 * Description: AI-powered chatbot widget for your WordPress site.
 * Version: 1.0.0
 * Author: {settings.app_name}
 */

if (!defined('ABSPATH')) exit;

function talkent_chatbot_enqueue() {{
    $bot_id = get_option('talkent_bot_id', '{bot_id}');
    $api_url = get_option('talkent_api_url', '{base_url}');

    wp_enqueue_script(
        'talkent-chatbot-config',
        '',
        array(),
        '1.0.0',
        true
    );
    wp_add_inline_script('talkent-chatbot-config',
        "window.CHATBOT_CONFIG = {{ botId: '" . esc_js($bot_id) . "', apiUrl: '" . esc_js($api_url) . "' }};"
    );
    wp_enqueue_script(
        'talkent-chatbot-widget',
        $api_url . '/static/chatbot-widget.js',
        array('talkent-chatbot-config'),
        '1.0.0',
        true
    );
}}
add_action('wp_enqueue_scripts', 'talkent_chatbot_enqueue');

// Settings page
function talkent_chatbot_menu() {{
    add_options_page(
        '{settings.app_name} Chatbot',
        '{settings.app_name} Chatbot',
        'manage_options',
        'talkent-chatbot',
        'talkent_chatbot_settings_page'
    );
}}
add_action('admin_menu', 'talkent_chatbot_menu');

function talkent_chatbot_settings_page() {{
    if (isset($_POST['talkent_save']) && check_admin_referer('talkent_settings')) {{
        update_option('talkent_bot_id', sanitize_text_field($_POST['talkent_bot_id']));
        update_option('talkent_api_url', esc_url_raw($_POST['talkent_api_url']));
        echo '<div class="updated"><p>Settings saved.</p></div>';
    }}
    $bot_id = get_option('talkent_bot_id', '{bot_id}');
    $api_url = get_option('talkent_api_url', '{base_url}');
    ?>
    <div class="wrap">
        <h1>{settings.app_name} Chatbot Settings</h1>
        <form method="post">
            <?php wp_nonce_field('talkent_settings'); ?>
            <table class="form-table">
                <tr>
                    <th><label for="talkent_bot_id">Bot ID</label></th>
                    <td><input type="text" id="talkent_bot_id" name="talkent_bot_id"
                        value="<?php echo esc_attr($bot_id); ?>" class="regular-text"></td>
                </tr>
                <tr>
                    <th><label for="talkent_api_url">API URL</label></th>
                    <td><input type="url" id="talkent_api_url" name="talkent_api_url"
                        value="<?php echo esc_attr($api_url); ?>" class="regular-text"></td>
                </tr>
            </table>
            <p class="submit">
                <input type="submit" name="talkent_save" class="button-primary" value="Save Settings">
            </p>
        </form>
    </div>
    <?php
}}

function talkent_register_settings() {{
    register_setting('talkent_chatbot', 'talkent_bot_id');
    register_setting('talkent_chatbot', 'talkent_api_url');
}}
add_action('admin_init', 'talkent_register_settings');
"""


@router.get("/widget/{bot_id}/shopify")
async def get_shopify_snippet(bot_id: str, request: Request):
    """Return Shopify Liquid snippet instructions for installing the widget."""
    base_url = str(request.base_url).rstrip("/")
    app_name = get_settings().app_name
    snippet = (
        f'<!-- {app_name} Chatbot -->\n'
        f'<script>\n'
        f'  window.CHATBOT_CONFIG = {{ botId: "{bot_id}", apiUrl: "{base_url}" }};\n'
        f'</script>\n'
        f'<script src="{base_url}/static/chatbot-widget.js" defer></script>'
    )
    return {
        "platform": "shopify",
        "instructions": [
            "1. Go to Shopify Admin → Online Store → Themes → Edit Code",
            "2. Open 'Layout/theme.liquid'",
            "3. Paste the following code just before the closing </body> tag",
            "4. Click Save",
        ],
        "code": snippet,
        "alternative": f"Or use the Shopify Script Tag API: POST /admin/api/2024-01/script_tags.json with src: {base_url}/static/chatbot-widget.js",
    }
