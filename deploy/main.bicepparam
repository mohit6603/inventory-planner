using 'main.bicep'

// Read from the environment, so the key never shows up in a file or on a command line.
param image = readEnvironmentVariable('IMAGE', '')
param anthropicApiKey = readEnvironmentVariable('ANTHROPIC_API_KEY', '')
