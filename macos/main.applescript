-- The Mac app for this project. install-app.command turns this script into a
-- stay-open app. It asks macos/launcher.sh to start the project in the
-- background, waits until it answers, and stops it when you quit the app.
-- All the real work happens in launcher.sh. This file is the same in every project.

on run
	try
		callLauncher("start")
	on error errorText
		showProblem(errorText)
		quit
	end try
end run

-- While starting, check every second. Once running, check every 10 seconds.
on idle
	try
		set theReply to callLauncher("tick")
	on error errorText
		set theReply to "fail" & tab & errorText
	end try
	if theReply begins with "ok" then
		return 10
	else if theReply begins with "wait" then
		return 1
	else if theReply begins with ("notify" & tab) then
		try
			display notification (text 8 thru -1 of theReply) with title (name of current application)
		end try
		return 1
	else if theReply begins with ("fail" & tab) then
		set problemText to "Something went wrong. The log may say why."
		if (length of theReply) > 5 then set problemText to text 6 thru -1 of theReply
		showProblem(problemText)
		quit
		return 1
	else
		quit
		return 1
	end if
end idle

-- Clicking the Dock icon opens the project in the browser again.
on reopen
	try
		callLauncher("open")
	end try
end reopen

on quit
	try
		callLauncher("stop")
	end try
	continue quit
end quit

on callLauncher(theCommand)
	set theApp to POSIX path of (path to me)
	if theApp does not end with "/" then set theApp to theApp & "/"
	set theRunner to theApp & "Contents/Resources/run.sh"
	return do shell script ((quoted form of theRunner) & " " & theCommand)
end callLauncher

-- Brings the app to the front first, so the message isn't hidden behind other windows.
on showProblem(problemText)
	try
		activate
		set theAnswer to display dialog problemText with title (name of current application) buttons {"Show Log", "OK"} default button "OK" with icon caution
		if button returned of theAnswer is "Show Log" then callLauncher("log")
	end try
end showProblem
