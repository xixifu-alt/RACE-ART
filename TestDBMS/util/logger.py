"""Logging utility class"""
import os
import sys
from datetime import datetime
from enum import Enum


class LogLevel(Enum):
    """Log level enumeration"""
    INFO = 1
    TRACE = 2
    VERBOSE = 3


class Logger:
    """Logger"""
    
    def __init__(self, folder: str, filename: str, level: int = LogLevel.INFO.value, mode: str = 'w'):
        """Initialize logger
        
        Args:
            folder: Log folder path
            filename: Log filename
            level: Log level
            mode: File open mode ('w'=overwrite, 'a'=append)
        """
        self.folder = folder
        self.filename = filename
        self.level = LogLevel(level)
        self.log_path = os.path.join(folder, filename)
        self.mode = mode
        
        # Ensure log directory exists
        os.makedirs(folder, exist_ok=True)
        
    def log(self, message: str, level: LogLevel = LogLevel.INFO):
        """Log message
        
        Args:
            message: Log message
            level: Message log level
        """
        if level.value <= self.level.value:
            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            log_message = f"[{timestamp}] [{level.name}] {message}"
            
            # Write to file
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(log_message + "\n")
            
            # Also output to console
            if level == LogLevel.INFO:
                print(log_message)
    
    def info(self, message: str):
        """Log INFO level message"""
        self.log(message, LogLevel.INFO)
    
    def trace(self, message: str):
        """Log TRACE level message"""
        self.log(message, LogLevel.TRACE)
    
    def verbose(self, message: str):
        """Log VERBOSE level message"""
        self.log(message, LogLevel.VERBOSE)

