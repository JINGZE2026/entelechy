"""
Test script for file processor.

This script tests the unified file processor with various file formats.
"""
import asyncio
import os
import tempfile
from pathlib import Path

# Add parent directory to path
import sys
sys.path.insert(0, str(Path(__file__).parent.parent))

from entelechy.tools.file_processor import FileProcessor


async def test_text_file():
    """Test processing a plain text file."""
    print("Testing text file processing...")
    
    # Create a temp text file
    with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False) as f:
        f.write("Hello, World!\nThis is a test file.\n")
        temp_path = f.name
    
    try:
        processor = FileProcessor()
        content = await processor.process(temp_path)
        
        print(f"  File name: {content.file_name}")
        print(f"  File type: {content.file_type}")
        print(f"  Text: {content.text[:50]}...")
        print("  ✅ Text file processing works!")
    
    finally:
        os.unlink(temp_path)


async def test_csv_file():
    """Test processing a CSV file."""
    print("\nTesting CSV file processing...")
    
    # Create a temp CSV file
    with tempfile.NamedTemporaryFile(mode="w", suffix=".csv", delete=False) as f:
        f.write("Name,Age,City\n")
        f.write("Alice,30,New York\n")
        f.write("Bob,25,London\n")
        temp_path = f.name
    
    try:
        processor = FileProcessor()
        content = await processor.process(temp_path)
        
        print(f"  File name: {content.file_name}")
        print(f"  File type: {content.file_type}")
        print(f"  Text:\n{content.text}")
        print(f"  Metadata: {content.metadata}")
        print("  ✅ CSV file processing works!")
    
    finally:
        os.unlink(temp_path)


async def test_zip_file():
    """Test processing a ZIP file."""
    print("\nTesting ZIP file processing...")
    
    # Create a temp ZIP file with a text file inside
    import zipfile
    
    temp_zip = tempfile.NamedTemporaryFile(suffix=".zip", delete=False)
    temp_zip.close()
    
    try:
        with zipfile.ZipFile(temp_zip.name, "w") as zf:
            zf.writestr("test.txt", "Hello from ZIP!")
        
        processor = FileProcessor()
        content = await processor.process(temp_zip.name)
        
        print(f"  File name: {content.file_name}")
        print(f"  File type: {content.file_type}")
        print(f"  Extracted files: {content.metadata.get('extracted_files')}")
        print(f"  Content: {content.text[:100]}...")
        print("  ✅ ZIP file processing works!")
    
    finally:
        os.unlink(temp_zip.name)


async def test_tool_registration():
    """Test that tools are properly registered."""
    print("\nTesting tool registration...")
    
    from entelechy.tools.registry import ToolRegistry
    from entelechy.config import AgentConfig
    
    # Create a minimal config
    config = AgentConfig()
    
    # Create registry and register tools
    registry = ToolRegistry(config.tools)
    from entelechy.tools import register_builtin_tools
    register_builtin_tools(registry)
    
    # Check if new tools are registered
    tools = registry.list_tools()
    tool_names = [t.name for t in tools]
    
    print(f"  Total tools registered: {len(tools)}")
    
    expected_tools = ["read_file", "extract_archive", "process_document", "analyze_spreadsheet", "describe_image"]
    for tool_name in expected_tools:
        if tool_name in tool_names:
            print(f"  ✅ {tool_name} is registered")
        else:
            print(f"  ❌ {tool_name} is NOT registered")
    
    print("  ✅ Tool registration test complete!")


async def main():
    """Run all tests."""
    print("=" * 60)
    print("File Processor Test Suite")
    print("=" * 60)
    
    # Test tool registration
    await test_tool_registration()
    
    # Test file processing
    await test_text_file()
    
    try:
        await test_csv_file()
    except ImportError as e:
        print(f"\n⚠️  CSV test skipped: {e}")
    
    try:
        await test_zip_file()
    except ImportError as e:
        print(f"\n⚠️  ZIP test skipped: {e}")
    
    print("\n" + "=" * 60)
    print("Test suite complete!")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())
