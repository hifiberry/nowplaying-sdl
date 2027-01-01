#!/usr/bin/env python3
"""
AudioControl API Client
Fetches now playing information from HiFiBerry AudioControl API
"""

import json
import urllib.request
import urllib.error
import time
import threading
import logging
from typing import Optional, Dict, Any

logger = logging.getLogger(__name__)


class AudioControlClient:
    """Client for fetching now playing data from HiFiBerry AudioControl API"""
    
    def __init__(self, api_url="http://localhost:1080/api", update_interval=1.0):
        """
        Initialize AudioControl client
        
        Args:
            api_url: Base URL of the AudioControl API
            update_interval: How often to poll for updates (seconds)
        """
        self.api_url = api_url.rstrip('/')
        self.update_interval = update_interval
        self.current_data = {}
        self.running = False
        self.thread = None
        self.error = None
        self.previous_song = None
        self.previous_state = None
        self.favorites_supported = None  # None=unknown, True=supported, False=not supported
        self.favorites_cache = {}  # Dict of {"artist|title": {is_fav: bool, time: float}}
        
    def fetch_now_playing(self) -> Dict[str, Any]:
        """Fetch the current now playing information from the AudioControl API"""
        try:
            url = f"{self.api_url}/now-playing"
            logger.debug(f"Fetching now playing from: {url}")
            
            request = urllib.request.Request(
                url,
                headers={'User-Agent': 'NowPlayingSDL/1.0'}
            )
            
            with urllib.request.urlopen(request, timeout=5) as response:
                data = response.read().decode('utf-8')
                result = json.loads(data)
                logger.debug(f"API response: {result}")
                
                # Also fetch player information
                try:
                    player_url = f"{self.api_url}/players"
                    player_request = urllib.request.Request(
                        player_url,
                        headers={'User-Agent': 'NowPlayingSDL/1.0'}
                    )
                    with urllib.request.urlopen(player_request, timeout=5) as player_response:
                        player_data = json.loads(player_response.read().decode('utf-8'))
                        result["player_info"] = player_data
                        logger.debug(f"Player info: {player_data}")
                except Exception as e:
                    logger.debug(f"Could not fetch player info: {e}")
                
                self.error = None
                return result
                
        except urllib.error.HTTPError as e:
            self.error = f"HTTP Error: {e.code} {e.reason}"
            logger.error(self.error)
            return {"error": self.error}
        except urllib.error.URLError as e:
            self.error = f"Connection Error: {e.reason}"
            logger.error(self.error)
            return {"error": self.error}
        except json.JSONDecodeError as e:
            self.error = f"Invalid JSON response"
            logger.error(f"{self.error}: {e}")
            return {"error": self.error}
        except Exception as e:
            self.error = f"Error: {str(e)}"
            logger.error(self.error)
            return {"error": self.error}
    
    def format_now_playing(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Format raw API data into a normalized structure"""
        if "error" in data:
            return {
                "artist": "",
                "title": "",
                "album": "",
                "cover_url": None,
                "state": "error",
                "position": None,
                "duration": None,
                "player_name": None,
                "error": data["error"]
            }
        
        song = data.get("song")
        if song is None:
            song = {}
        
        state = data.get("state", "unknown")
        player_name = None
        
        # Get active player name
        player_info = data.get("player_info", {})
        if player_info:
            for player in player_info.get("players", []):
                if player.get("state") in ["playing", "paused"]:
                    player_name = player.get("name")
                    break
        
        # Get cover art URL if available (try multiple field names)
        cover_url = song.get("coverart_url") or song.get("cover_art_url") or song.get("coverUrl") or song.get("artUrl")
        
        # Clear data if stopped or paused
        if state.lower() in ["stopped", "paused"]:
            artist = ""
            title = ""
            album = ""
            cover_url = None
        else:
            artist = song.get("artist", "")
            title = song.get("title", "")
            album = song.get("album", "")
        
        logger.debug(f"Formatted data - title: {title}, artist: {artist}, cover_url: {cover_url}")
        
        # Check if this track is in favorites
        is_fav = self.is_favorite(title, artist) if title and artist else False
        
        return {
            "artist": artist,
            "title": title,
            "album": album,
            "cover_url": cover_url,
            "state": state,
            "position": data.get("position"),
            "duration": song.get("duration"),
            "player_name": player_name,
            "is_favorite": is_fav
        }
    
    def get_current_data(self) -> Dict[str, Any]:
        """Get the most recent now playing data"""
        return self.current_data
    
    def _update_loop(self):
        """Background thread that polls for updates"""
        while self.running:
            raw_data = self.fetch_now_playing()
            new_data = self.format_now_playing(raw_data)
            
            # Poll volume state
            volume_data = self.get_volume()
            if volume_data:
                new_data['volume'] = volume_data.get('percentage', 50)
            else:
                # Default to 50 if volume not available
                new_data['volume'] = 50
            
            # Check for changes
            current_song = (new_data.get('title'), new_data.get('artist'))
            current_state = new_data.get('state')
            
            if current_song != self.previous_song and current_song != ('', ''):
                logger.info(f"Now playing: {new_data.get('artist')} - {new_data.get('title')}")
                self.previous_song = current_song
            
            if current_state != self.previous_state:
                logger.info(f"Playback state changed: {self.previous_state} -> {current_state}")
                self.previous_state = current_state
            
            self.current_data = new_data
            time.sleep(self.update_interval)
    
    def start(self):
        """Start background polling"""
        if self.running:
            return
        
        self.running = True
        self.thread = threading.Thread(target=self._update_loop, daemon=True)
        self.thread.start()
        
        # Do initial fetch synchronously
        raw_data = self.fetch_now_playing()
        self.current_data = self.format_now_playing(raw_data)
        
        # Get initial volume state
        volume_data = self.get_volume()
        if volume_data:
            self.current_data['volume'] = volume_data.get('percentage', 50)
        else:
            self.current_data['volume'] = 50
        
        # Check if favorites API is available
        self.check_favorites_support()
    
    def stop(self):
        """Stop background polling"""
        self.running = False
        if self.thread:
            self.thread.join(timeout=2)
    
    def is_connected(self) -> bool:
        """Check if connection is working"""
        return self.error is None
    
    def check_favorites_support(self) -> bool:
        """Check if favorites API is available by checking providers
        
        Returns:
            True if supported (has enabled providers), False otherwise
        """
        # If we already checked, return cached result
        if self.favorites_supported is not None:
            return self.favorites_supported
        
        try:
            url = f"{self.api_url}/favourites/providers"
            logger.debug(f"Checking favorites providers: {url}")
            
            request = urllib.request.Request(
                url,
                headers={'User-Agent': 'NowPlayingSDL/1.0'}
            )
            
            with urllib.request.urlopen(request, timeout=5) as response:
                data = response.read().decode('utf-8')
                result = json.loads(data)
                logger.debug(f"Favorites providers response: {result}")
                
                # Check if there are any enabled providers
                enabled_count = result.get('enabled_count', 0)
                if enabled_count > 0:
                    self.favorites_supported = True
                    logger.info(f"Favorites API is available ({enabled_count} provider(s) enabled)")
                else:
                    self.favorites_supported = False
                    logger.info("Favorites API available but no providers enabled")
                
                return self.favorites_supported
                
        except urllib.error.HTTPError as e:
            if e.code == 404:
                # Endpoint not available
                logger.info("Favorites API not available (404) - feature disabled")
                self.favorites_supported = False
            else:
                logger.warning(f"HTTP error checking favorites providers: {e.code} {e.reason}")
                # Don't mark as unsupported for other errors
            return False
        except Exception as e:
            logger.warning(f"Error checking favorites providers: {e}")
            return False
    
    def is_favorite(self, title: str, artist: str) -> bool:
        """Check if the current track is in favorites
        
        Args:
            title: Song title
            artist: Song artist
        
        Returns:
            True if the track is in favorites, False otherwise
        """
        # Return False if API not supported
        if self.favorites_supported is False:
            return False
        
        if not title or not artist:
            return False
        
        # Check cache first (valid for 2 seconds)
        cache_key = f"{artist}|{title}"
        current_time = time.time()
        if self.favorites_cache and cache_key in self.favorites_cache:
            cache_entry = self.favorites_cache[cache_key]
            if current_time - cache_entry['time'] < 2.0:
                return cache_entry['is_fav']
        
        try:
            # URL encode the parameters
            import urllib.parse
            params = urllib.parse.urlencode({'artist': artist, 'title': title})
            url = f"{self.api_url}/favourites/is_favourite?{params}"
            logger.debug(f"Checking if favorite: {url}")
            
            request = urllib.request.Request(
                url,
                headers={'User-Agent': 'NowPlayingSDL/1.0'}
            )
            
            with urllib.request.urlopen(request, timeout=5) as response:
                data = response.read().decode('utf-8')
                result = json.loads(data)
                logger.debug(f"is_favourite response: {result}")
                
                # Mark as supported
                self.favorites_supported = True
                
                # Parse response: {"Ok":{"is_favourite":false,"providers":[]}}
                is_fav = False
                if "Ok" in result and "is_favourite" in result["Ok"]:
                    is_fav = result["Ok"]["is_favourite"]
                
                # Cache the result
                if self.favorites_cache is None:
                    self.favorites_cache = {}
                self.favorites_cache[cache_key] = {'is_fav': is_fav, 'time': current_time}
                
                return is_fav
                
        except urllib.error.HTTPError as e:
            if e.code == 404:
                if self.favorites_supported is None:
                    logger.info("Favorites API not available (404) - feature disabled")
                self.favorites_supported = False
            else:
                logger.error(f"HTTP error checking favorite: {e.code} {e.reason}")
            return False
        except Exception as e:
            logger.error(f"Error checking favorite: {e}")
            return False
    
    def add_favorite(self, title: str, artist: str, album: str = None) -> bool:
        """Add current track to favorites
        
        Args:
            title: Song title
            artist: Song artist
            album: Song album (optional)
        
        Returns:
            True if successful, False otherwise
        """
        # Return False if API not supported
        if self.favorites_supported is False:
            return False
        
        if not title or not artist:
            logger.warning("Cannot add favorite: missing title or artist")
            return False
        
        try:
            url = f"{self.api_url}/favourites/add"
            logger.info(f"Adding to favorites: {artist} - {title}")
            
            # Prepare the data
            data = {
                "title": title,
                "artist": artist
            }
            if album:
                data["album"] = album
            
            json_data = json.dumps(data).encode('utf-8')
            
            request = urllib.request.Request(
                url,
                data=json_data,
                headers={
                    'User-Agent': 'NowPlayingSDL/1.0',
                    'Content-Type': 'application/json'
                },
                method='POST'
            )
            
            with urllib.request.urlopen(request, timeout=5) as response:
                logger.info(f"Added to favorites: {response.status}")
                # Invalidate cache for this track
                cache_key = f"{artist}|{title}"
                if self.favorites_cache and cache_key in self.favorites_cache:
                    del self.favorites_cache[cache_key]
                self.favorites_supported = True
                return response.status == 200
                
        except urllib.error.HTTPError as e:
            if e.code == 404:
                if self.favorites_supported is None:
                    logger.info("Favorites API not available (404) - feature disabled")
                self.favorites_supported = False
            else:
                logger.error(f"HTTP error adding to favorites: {e.code} {e.reason}")
            return False
        except Exception as e:
            logger.error(f"Error adding to favorites: {e}")
            return False
    
    def remove_favorite(self, title: str, artist: str) -> bool:
        """Remove track from favorites
        
        Args:
            title: Song title
            artist: Song artist
        
        Returns:
            True if successful, False otherwise
        """
        # Return False if API not supported
        if self.favorites_supported is False:
            return False
        
        if not title or not artist:
            logger.warning("Cannot remove favorite: missing title or artist")
            return False
        
        try:
            url = f"{self.api_url}/favourites/remove"
            logger.info(f"Removing from favorites: {artist} - {title}")
            
            # Prepare the data
            data = {
                "title": title,
                "artist": artist
            }
            
            json_data = json.dumps(data).encode('utf-8')
            
            request = urllib.request.Request(
                url,
                data=json_data,
                headers={
                    'User-Agent': 'NowPlayingSDL/1.0',
                    'Content-Type': 'application/json'
                },
                method='POST'
            )
            
            with urllib.request.urlopen(request, timeout=5) as response:
                logger.info(f"Removed from favorites: {response.status}")
                # Invalidate cache for this track
                cache_key = f"{artist}|{title}"
                if self.favorites_cache and cache_key in self.favorites_cache:
                    del self.favorites_cache[cache_key]
                self.favorites_supported = True
                return response.status == 200
                
        except urllib.error.HTTPError as e:
            if e.code == 404:
                if self.favorites_supported is None:
                    logger.info("Favorites API not available (404) - feature disabled")
                self.favorites_supported = False
            else:
                logger.error(f"HTTP error removing from favorites: {e.code} {e.reason}")
            return False
        except Exception as e:
            logger.error(f"Error removing from favorites: {e}")
            return False
    
    def toggle_favorite(self, title: str, artist: str, album: str = None) -> bool:
        """Toggle favorite status of current track
        
        Args:
            title: Song title
            artist: Song artist
            album: Song album (optional)
        
        Returns:
            True if now favorited, False if unfavorited or error
        """
        if self.is_favorite(title, artist):
            self.remove_favorite(title, artist)
            return False
        else:
            self.add_favorite(title, artist, album)
            return True
    
    def send_player_command(self, command: str, player_name: str = None) -> bool:
        """Send a command to a specific player or the active player
        
        Args:
            command: Command to send (play, pause, playpause, stop, next, previous, etc.)
            player_name: Name of the player to send command to. If None, uses 'active'
        
        Returns:
            True if successful, False otherwise
        """
        try:
            # Use player_name if provided, otherwise default to 'active'
            player = player_name if player_name else 'active'
            url = f"{self.api_url}/player/{player}/command/{command}"
            logger.debug(f"Sending player command '{command}' to player '{player}'")
            
            request = urllib.request.Request(
                url,
                method='POST',
                headers={'User-Agent': 'NowPlayingSDL/1.0'}
            )
            
            with urllib.request.urlopen(request, timeout=5) as response:
                data = response.read().decode('utf-8')
                result = json.loads(data)
                
                if result.get('success'):
                    logger.debug(f"Command '{command}' sent successfully to '{player}'")
                    return True
                else:
                    logger.warning(f"Command '{command}' failed for '{player}': {result.get('message')}")
                    return False
                    
        except urllib.error.HTTPError as e:
            logger.error(f"HTTP error sending command '{command}' to '{player}': {e.code} {e.reason}")
            return False
        except Exception as e:
            logger.error(f"Error sending command '{command}' to '{player}': {e}")
            return False
    
    def play(self, player_name: str = None) -> bool:
        """Start playback
        
        Args:
            player_name: Name of the player. If None, uses active player
        """
        return self.send_player_command('play', player_name)
    
    def pause(self, player_name: str = None) -> bool:
        """Pause playback
        
        Args:
            player_name: Name of the player. If None, uses active player
        """
        return self.send_player_command('pause', player_name)
    
    def play_pause(self, player_name: str = None) -> bool:
        """Toggle play/pause
        
        Args:
            player_name: Name of the player. If None, uses active player
        """
        return self.send_player_command('playpause', player_name)
    
    def stop_playback(self, player_name: str = None) -> bool:
        """Stop playback
        
        Args:
            player_name: Name of the player. If None, uses active player
        """
        return self.send_player_command('stop', player_name)
    
    def next_track(self, player_name: str = None) -> bool:
        """Skip to next track
        
        Args:
            player_name: Name of the player. If None, uses active player
        """
        return self.send_player_command('next', player_name)
    
    def previous_track(self, player_name: str = None) -> bool:
        """Skip to previous track
        
        Args:
            player_name: Name of the player. If None, uses active player
        """
        return self.send_player_command('previous', player_name)
    
    def get_volume(self) -> Optional[Dict[str, Any]]:
        """Get current volume state
        
        Returns:
            Dictionary with volume information or None if unavailable
            Example: {"percentage": 75.0, "decibels": -12.0, "raw_value": 120}
        """
        try:
            url = f"{self.api_url}/volume/state"
            logger.debug(f"Getting volume state: {url}")
            
            request = urllib.request.Request(
                url,
                headers={'User-Agent': 'NowPlayingSDL/1.0'}
            )
            
            with urllib.request.urlopen(request, timeout=5) as response:
                data = response.read().decode('utf-8')
                result = json.loads(data)
                logger.debug(f"Volume state response: {result}")
                return result
                
        except urllib.error.HTTPError as e:
            if e.code == 503:
                logger.debug("Volume control not available on this device")
            else:
                logger.error(f"HTTP error getting volume: {e.code} {e.reason}")
            return None
        except Exception as e:
            logger.error(f"Error getting volume: {e}")
            return None
    
    def set_volume(self, percentage: float) -> bool:
        """Set volume to a specific percentage
        
        Args:
            percentage: Volume level (0-100)
        
        Returns:
            True if successful, False otherwise
        """
        if not 0 <= percentage <= 100:
            logger.warning(f"Volume percentage {percentage} is out of range (0-100)")
            return False
        
        try:
            url = f"{self.api_url}/volume/set"
            logger.info(f"Setting volume to {percentage}%")
            
            data = {"percentage": percentage}
            json_data = json.dumps(data).encode('utf-8')
            
            request = urllib.request.Request(
                url,
                data=json_data,
                headers={
                    'User-Agent': 'NowPlayingSDL/1.0',
                    'Content-Type': 'application/json'
                },
                method='POST'
            )
            
            with urllib.request.urlopen(request, timeout=5) as response:
                data = response.read().decode('utf-8')
                result = json.loads(data)
                
                if result.get('success'):
                    logger.info(f"Volume set to {percentage}%")
                    return True
                else:
                    logger.warning(f"Failed to set volume: {result.get('message')}")
                    return False
                    
        except urllib.error.HTTPError as e:
            logger.error(f"HTTP error setting volume: {e.code} {e.reason}")
            return False
        except Exception as e:
            logger.error(f"Error setting volume: {e}")
            return False
    
    def volume_up(self, amount: float = 5.0) -> bool:
        """Increase volume by a percentage amount
        
        Args:
            amount: Percentage to increase (default: 5.0)
        
        Returns:
            True if successful, False otherwise
        """
        try:
            import urllib.parse
            params = urllib.parse.urlencode({'amount': amount})
            url = f"{self.api_url}/volume/increase?{params}"
            logger.debug(f"Increasing volume by {amount}%")
            
            request = urllib.request.Request(
                url,
                method='POST',
                headers={'User-Agent': 'NowPlayingSDL/1.0'}
            )
            
            with urllib.request.urlopen(request, timeout=5) as response:
                data = response.read().decode('utf-8')
                result = json.loads(data)
                
                if result.get('success'):
                    logger.info(f"Volume increased: {result.get('message')}")
                    return True
                else:
                    logger.warning(f"Failed to increase volume: {result.get('message')}")
                    return False
                    
        except urllib.error.HTTPError as e:
            logger.error(f"HTTP error increasing volume: {e.code} {e.reason}")
            return False
        except Exception as e:
            logger.error(f"Error increasing volume: {e}")
            return False
    
    def volume_down(self, amount: float = 5.0) -> bool:
        """Decrease volume by a percentage amount
        
        Args:
            amount: Percentage to decrease (default: 5.0)
        
        Returns:
            True if successful, False otherwise
        """
        try:
            import urllib.parse
            params = urllib.parse.urlencode({'amount': amount})
            url = f"{self.api_url}/volume/decrease?{params}"
            logger.debug(f"Decreasing volume by {amount}%")
            
            request = urllib.request.Request(
                url,
                method='POST',
                headers={'User-Agent': 'NowPlayingSDL/1.0'}
            )
            
            with urllib.request.urlopen(request, timeout=5) as response:
                data = response.read().decode('utf-8')
                result = json.loads(data)
                
                if result.get('success'):
                    logger.info(f"Volume decreased: {result.get('message')}")
                    return True
                else:
                    logger.warning(f"Failed to decrease volume: {result.get('message')}")
                    return False
                    
        except urllib.error.HTTPError as e:
            logger.error(f"HTTP error decreasing volume: {e.code} {e.reason}")
            return False
        except Exception as e:
            logger.error(f"Error decreasing volume: {e}")
            return False
    
    def mute_toggle(self) -> bool:
        """Toggle mute on/off (toggles between 0% and 50% volume)
        
        Returns:
            True if successful, False otherwise
        """
        try:
            url = f"{self.api_url}/volume/mute"
            logger.debug("Toggling mute")
            
            request = urllib.request.Request(
                url,
                method='POST',
                headers={'User-Agent': 'NowPlayingSDL/1.0'}
            )
            
            with urllib.request.urlopen(request, timeout=5) as response:
                data = response.read().decode('utf-8')
                result = json.loads(data)
                
                if result.get('success'):
                    logger.info(f"Mute toggled: {result.get('message')}")
                    return True
                else:
                    logger.warning(f"Failed to toggle mute: {result.get('message')}")
                    return False
                    
        except urllib.error.HTTPError as e:
            logger.error(f"HTTP error toggling mute: {e.code} {e.reason}")
            return False
        except Exception as e:
            logger.error(f"Error toggling mute: {e}")
            return False
