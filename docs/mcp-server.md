# MApper connector for AI assistants (beta)

The connector lets an AI assistant, such as Claude, read the project that is open in MApper and run calculations in it. You ask in your own words, and the assistant answers with MApper's numbers.

It can:

- list the products, impact methods, scenarios and fleet systems of the project
- show the stages, materials and quantities of a product
- calculate a product, compare products, and calculate a fleet
- read or calculate an absolute sustainability assessment (AESA)

**It cannot edit a project.** It has no function to change, add or delete anything, or to switch to another project.

## Only the demo project, for now

The connector works only with MApper's demo project, whose data is fictional. Your own projects may contain ecoinvent data, and ecoinvent has not yet confirmed that results based on it may be sent to an AI service. With another project open, the assistant is told only its name and gets no data from it.

To open the demo project, choose **MApper demo (synthetic data)** in MApper's project menu. If it is not there yet, open a project without databases, go to **Database Explorer** and click **Load demo project (no licence needed)**.

Do not cite results from the demo project. They describe no real product.

## Install it in Claude Desktop (macOS and Windows)

You need MApper and [Claude Desktop](https://claude.com/download). You do not need to install Node.js.

1. Download `MApper-MCP_<version>.mcpb` from the [MApper release](https://github.com/leofrht-jpg/MApper-Software/releases/latest). It is the same file for macOS and Windows.
2. In Claude Desktop, open **Settings**, then **Extensions**. In some versions Extensions is under **Settings**, **Desktop app**.
3. Drag the file into that window. You can also use **Advanced settings**, **Install Extension…**.
4. Check that the name is **MApper (beta)** and click **Install**. Claude may warn that the extension is not signed.

If the installation is refused, your organisation may allow only signed or approved extensions. Ask its Claude administrator.

To update, install the file of the newer version the same way. To remove the connector, uninstall it under **Extensions**.

## Install it in Claude Code

You need [Node.js](https://nodejs.org) 20 or newer.

1. Download the same `.mcpb` file. It is a zip archive, so you can unpack it into a folder that you keep:

   ```bash
   unzip MApper-MCP_<version>.mcpb -d ~/mapper-mcp
   ```

   On Windows, change the file ending to `.zip` and choose **Extract All**.
2. Add the connector, with the full path of the file in that folder:

   ```bash
   claude mcp add --scope user mapper -- node ~/mapper-mcp/server/mapper-mcp.mjs
   ```

3. Check it with `claude mcp list`, or with `/mcp` inside Claude Code. To remove it: `claude mcp remove mapper`.

On macOS, do not use a folder whose path contains `mapper-backend`. MApper ends such processes when it starts and quits.

## Use it

Open MApper before you ask. The connector does not start MApper; if it is closed, the assistant tells you to open it. It always works on the project that is open in MApper at that moment.

Three questions to try with the demo project:

1. "Which products are in the project open in MApper, and what are they made of?"
2. "Compare the climate change impact of the battery-electric and the combustion vehicle over 15 years of use, with EF v3.1. Which stage matters most for each?"
3. "Calculate the climate change impact of the fleet from 2025 to 2050 with EF v3.1. In which year is it highest?"

The assistant may ask for stage amounts, such as the years of use. It should not guess them. Check that its answer names the method, the unit and the amounts it used.

### While a calculation runs

- A calculation in the MApper window may have to wait for one started by the assistant, and the other way round.
- You cannot change project in MApper until the calculation ends. (MApper 0.5.6 and older do not prevent it: there, do not change project during a calculation.)
- MApper has no Stop button for a fleet calculation started by the assistant. Ask the assistant to stop it.
- Stop a running fleet calculation before you quit Claude Desktop. Otherwise it may go on in MApper until it is finished.

### Results are not saved

Results exist only in the conversation. MApper does not store them, and there is no Excel export. **Calculate and export a number for a publication in MApper itself**, where the export records how it was made. An assistant can also make mistakes when it repeats or interprets a number.

## What is sent to the AI service

The connector talks only to the MApper on your own computer. It gives its answers to the assistant's app, and that app sends them to the AI service, together with your questions. The terms of that service apply.

| Sent, when the assistant asks for it | Not sent |
|---|---|
| The name of the open project (also when it is not the demo project) | Your Brightway databases and files |
| Names of products, stages, components and materials, with quantities, units and expressions | The inventory (exchanges) of database activities |
| Names of impact methods, databases, parameter cases, fleet scenarios and saved AESA assessments | Codes, names and locations of the database activities your materials are linked to |
| Results: totals, per stage, material, year and cohort, and AESA ratios | Contribution trees and MApper's log files |

The connector does not keep results after the assistant's app closes, and its own log holds no project contents.

## If something does not work

| What you see | What to do |
|---|---|
| "Open MApper first." | Start MApper and wait until its window has loaded, then ask again. |
| "For now this connector works only with the MApper demo project." | Open the demo project in MApper. |
| The assistant does not use MApper | Check in Claude Desktop that the extension is on, and name MApper in your question. |
| The project was changed during a calculation | Ask again. No numbers were given, because they could belong to either project. |

Report a problem on [GitHub](https://github.com/leofrht-jpg/MApper-Software/issues).
